"""FastAPI + Jinja 页面装配：派发工作台、路线、站点、回执与导出。"""
from __future__ import annotations

import csv
import io
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from drop_route.adapters import db
from drop_route.adapters.model_api import OpenAICompatibleClient
from drop_route.app import review_task, service
from drop_route.app.ai_review import review_markdown
from drop_route.app.assistant import generate_draft
from drop_route.domain._base import DomainError, NotFound, RevisionConflict, now_iso
from drop_route.domain.engine import run as legacy_run
from drop_route.iface.config import PRODUCT
from drop_route.iface.settings_store import SettingsError, SettingsStore
from drop_route.ports.model_client import ModelClient, ModelError

ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = Path(os.getenv("DROP_ROUTE_SETTINGS", str(ROOT / "data" / "settings.json")))
SLUG = str(PRODUCT.get("slug") or "drop-route")
settings_store = SettingsStore(SETTINGS_PATH, default_unit="kg")
TEMPLATES = Jinja2Templates(directory=str(ROOT / "templates"))
TEMPLATES.env.globals["config_fingerprint"] = (
    lambda: review_task.config_fingerprint(settings_store.ai_config() or {})
)
TEMPLATES.env.globals["current_destination"] = lambda: review_task.destination_label(settings_store.ai_config() or {})
TEMPLATES.env.globals["current_model"] = lambda: (settings_store.ai_config() or {}).get("model", "")
TEMPLATES.env.globals["p"] = PRODUCT
try:
    _dist_version = __import__("importlib.metadata", fromlist=["version"]).version
    PRODUCT["version"] = _dist_version(PRODUCT.get("slug") or PRODUCT["name"].lower())
except Exception:
    pass

app = FastAPI(title=str(PRODUCT["name"]))
app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")
db.init_db()

LEGACY_FIELDS: list[dict[str, Any]] = [
    {"name": "stops", "label": "站点（stop,window,kg,priority）", "rows": 10},
    {"name": "teams", "label": "队伍（team,cap,start,end）", "rows": 4},
]
FIELDS: list[dict[str, Any]] = cast(list[dict[str, Any]], PRODUCT["fields"])
SAMPLE: dict[str, Any] = cast(dict[str, Any], PRODUCT["sample"])
LEGACY_SAMPLE = {
    "stops": "stop,window,kg,priority\nS1,08:00-10:00,80,高\nS2,08:00-10:00,60,高\nS3,09:00-11:00,40,中\nS4,10:00-12:00,100,高\nS5,10:00-12:00,50,中\nS6,11:00-13:00,30,低\nS7,08:00-09:00,90,高\nS8,12:00-14:00,70,中\nS9,08:00-10:00,20,低\nS10,09:00-11:00,45,中\nS11,13:00-15:00,60,低\nS12,08:00-09:00,120,高",
    "teams": "team,cap,start,end\nT1,400,08:00,12:00\nT2,300,09:00,15:00",
}


def load_settings() -> dict[str, Any]:
    return settings_store.read()


def build_model_client(config: dict[str, str]) -> ModelClient:
    return OpenAICompatibleClient(
        config["base_url"], config["model"], config["api_key"],
        ROOT / "prompts" / f"{SLUG}_extract.md",
    )


def _page(request: Request, template: str, context: dict[str, Any] | None = None,
          status_code: int = 200) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(request, template, context or {}, status_code=status_code)


def _current_batch_id() -> str:
    batch = db.get_batch()
    return batch["id"] if batch else ""


def _notice(request: Request) -> str:
    flags = {
        "planned": "新路线草案已生成；确认后才会进入领队任务页。",
        "confirmed": "路线已确认，领队现在可以按下一站执行。",
        "receipt": "实送回执已记录，路线版本已更新。",
        "rescheduled": "改期已记录，原站点从当前路线中移出。",
        "added": "站点已登记；请重排路线把它排入今天。",
        "saved": "设置已保存。",
        "tested": "模型连接测试成功。",
        "deleted": "模型 Key 已删除。",
    }
    for key, value in flags.items():
        if request.query_params.get(key):
            return value
    return ""


def _conflict(request: Request, exc: RevisionConflict, back: str) -> HTMLResponse:
    return _page(request, "409.html", {"message": str(exc), "back": back}, status_code=409)


async def _stop_values(request: Request) -> dict[str, str]:
    form = await request.form()
    return {str(field["name"]): str(form.get(str(field["name"]), "")) for field in FIELDS}


@app.get("/health")
def health() -> dict[str, Any]:
    counts = db.summary_counts()
    return {
        "status": "ok",
        "version": PRODUCT["version"],
        "batches": counts["batches"],
        "stops": counts["stops"],
        "assigned": counts["assigned"],
        "unassigned": counts["unassigned"],
        "receipts": counts["receipts"],
        "revision": counts["revision"],
    }


@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    data = service.workbench()
    return _page(request, "landing.html", {"data": data, "sample": data.get("summary", "")})


@app.get("/app", response_class=HTMLResponse)
def workbench(request: Request):
    data = service.workbench(request.query_params.get("batch") or None)
    return _page(request, "workbench.html", {
        "data": data,
        "notice": _notice(request),
        "error": "",
    })


@app.get("/app/batches", response_class=HTMLResponse)
def batches(request: Request):
    return _page(request, "batches.html", {"batches": db.list_batches()})


@app.get("/app/batches/{batch_id}", response_class=HTMLResponse)
def batch_detail(request: Request, batch_id: str):
    data = service.batch_detail(batch_id)
    if data is None:
        return _page(request, "404.html", {"message": "派发批次不存在"}, 404)
    return _page(request, "batch_detail.html", {"data": data, "notice": _notice(request)})


@app.post("/app/batches/{batch_id}/plan")
def plan_batch(request: Request, batch_id: str, strategy: str = Form("priority"),
               base_revision: int = Form(0)):
    try:
        revision_id = db.plan_revision(batch_id, strategy, base_revision)
    except RevisionConflict as exc:
        return _conflict(request, exc, f"/app/batches/{batch_id}")
    except (DomainError, NotFound) as exc:
        return _page(request, "400.html", {"message": str(exc), "back": f"/app/batches/{batch_id}"}, 400)
    return RedirectResponse(f"/app/routes/{revision_id}?planned=1", status_code=303)


@app.get("/app/batches/{batch_id}/stops/new", response_class=HTMLResponse)
def new_stop(request: Request, batch_id: str):
    batch = db.get_batch(batch_id)
    if batch is None:
        return _page(request, "404.html", {"message": "派发批次不存在"}, 404)
    values = dict(SAMPLE) if request.query_params.get("sample") else {str(f["name"]): "" for f in FIELDS}
    draft = None
    draft_id = request.query_params.get("draft")
    if draft_id:
        draft = db.get_assistant_draft(draft_id)
        if draft:
            values.update({k: str(v) for k, v in draft["fields"].items()})
    return _page(request, "stop_form.html", {
        "batch": batch, "values": values, "draft": draft, "error": "",
        "base_revision": batch["revision"],
    })


@app.post("/app/batches/{batch_id}/stops/new")
async def create_stop(request: Request, batch_id: str, base_revision: int = Form(0)):
    values = await _stop_values(request)
    try:
        stop_id = db.add_stop(batch_id, values, base_revision)
    except RevisionConflict as exc:
        return _conflict(request, exc, f"/app/batches/{batch_id}/stops/new")
    except (DomainError, NotFound) as exc:
        batch = db.get_batch(batch_id)
        return _page(request, "stop_form.html", {
            "batch": batch, "values": values, "draft": None, "error": str(exc),
            "base_revision": batch["revision"] if batch else 0,
        }, status_code=400)
    return RedirectResponse(f"/app/stops/{stop_id}?added=1", status_code=303)


@app.get("/app/stops", response_class=HTMLResponse)
def stops(request: Request):
    data = service.stops_page(
        request.query_params.get("batch") or None,
        request.query_params.get("team", ""),
        request.query_params.get("state", ""),
    )
    return _page(request, "stops.html", {"data": data, "notice": _notice(request)})


@app.get("/app/stops/{stop_id}", response_class=HTMLResponse)
def stop_detail(request: Request, stop_id: str):
    data = service.stop_detail(stop_id)
    if data is None:
        return _page(request, "404.html", {"message": "站点不存在"}, 404)
    return _page(request, "stop_detail.html", {
        "data": data, "notice": _notice(request), "error": request.query_params.get("error", ""),
    })


@app.post("/app/stops/{stop_id}/receipt")
def save_receipt(request: Request, stop_id: str, status: str = Form("delivered"),
                 delivered_kg: int = Form(0), note: str = Form(""),
                 base_revision: int = Form(0), recorded_by: str = Form("调度台")):
    try:
        db.record_receipt(stop_id, status, delivered_kg, note, base_revision, recorded_by)
    except RevisionConflict as exc:
        return _conflict(request, exc, f"/app/stops/{stop_id}")
    except (DomainError, NotFound) as exc:
        data = service.stop_detail(stop_id)
        return _page(request, "stop_detail.html", {"data": data, "notice": "", "error": str(exc)}, 400)
    return RedirectResponse(f"/app/stops/{stop_id}?receipt=1", status_code=303)


@app.post("/app/stops/{stop_id}/reschedule")
def reschedule(request: Request, stop_id: str, reschedule_to: str = Form(""),
               note: str = Form(""), base_revision: int = Form(0),
               recorded_by: str = Form("调度台")):
    try:
        db.reschedule_stop(stop_id, reschedule_to, note, base_revision, recorded_by)
    except RevisionConflict as exc:
        return _conflict(request, exc, f"/app/stops/{stop_id}")
    except (DomainError, NotFound) as exc:
        data = service.stop_detail(stop_id)
        return _page(request, "stop_detail.html", {"data": data, "notice": "", "error": str(exc)}, 400)
    return RedirectResponse(f"/app/stops/{stop_id}?rescheduled=1", status_code=303)


@app.get("/app/routes", response_class=HTMLResponse)
def routes(request: Request):
    data = service.workbench(request.query_params.get("batch") or None)
    return _page(request, "routes.html", {"data": data, "notice": _notice(request)})


@app.get("/app/routes/{revision_id}", response_class=HTMLResponse)
def route_detail(request: Request, revision_id: str):
    data = service.route_detail(revision_id)
    if data is None:
        return _page(request, "404.html", {"message": "路线版本不存在"}, 404)
    return _page(request, "route_detail.html", {"data": data, "notice": _notice(request)})


@app.post("/app/routes/{revision_id}/confirm")
def confirm_route(request: Request, revision_id: str, base_revision: int = Form(0)):
    try:
        db.confirm_revision(revision_id, base_revision)
    except RevisionConflict as exc:
        return _conflict(request, exc, f"/app/routes/{revision_id}")
    except (DomainError, NotFound) as exc:
        data = service.route_detail(revision_id)
        return _page(request, "route_detail.html", {"data": data, "notice": "", "error": str(exc)}, 400)
    return RedirectResponse(f"/app/routes/{revision_id}?confirmed=1", status_code=303)


@app.get("/app/teams", response_class=HTMLResponse)
def teams(request: Request):
    data = service.workbench(request.query_params.get("batch") or None)
    return _page(request, "teams.html", {"data": data})


@app.get("/app/teams/{team_id}", response_class=HTMLResponse)
def team_route(request: Request, team_id: str, revision: str = ""):
    data = service.workbench(request.query_params.get("batch") or None)
    if revision:
        data = service.route_detail(revision) or data
    team = next((row for row in data.get("teams", []) if row["team_code"] == team_id), None)
    if team is None:
        return _page(request, "404.html", {"message": "队伍不存在"}, 404)
    return _page(request, "team.html", {"data": data, "team": team, "notice": _notice(request)})


@app.get("/app/receipts", response_class=HTMLResponse)
def receipts(request: Request):
    data = service.workbench(request.query_params.get("batch") or None)
    stops = {stop["id"]: stop for stop in data.get("stops", [])}
    rows = []
    for receipt in data.get("receipts", {}).values():
        stop = stops.get(receipt["stop_id"], {})
        rows.append({**receipt, "stop": stop})
    rows.sort(key=lambda row: row.get("recorded_at", ""), reverse=True)
    return _page(request, "receipts.html", {"data": data, "receipts": rows})


@app.get("/app/exports", response_class=HTMLResponse)
def exports(request: Request):
    batch = db.get_batch(request.query_params.get("batch") or None)
    index = service.export_index(batch["id"] if batch else None) if batch else {"detail": {}, "files": []}
    return _page(request, "exports.html", {"data": index["detail"], "files": index["files"]})


@app.get("/app/exports/{name}")
def download_export(name: str):
    batch = db.get_batch()
    if batch is None:
        return PlainTextResponse("没有可导出的批次", status_code=404)
    files = service.export_files(batch["id"])
    if name not in files:
        return PlainTextResponse("导出文件不存在", status_code=404)
    media = "application/zip" if name.endswith(".zip") else "text/csv; charset=utf-8" if name.endswith(".csv") else "application/json; charset=utf-8" if name.endswith(".json") else "text/markdown; charset=utf-8"
    return Response(files[name], media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/app/assistant", response_class=HTMLResponse)
def assistant_page(request: Request):
    batch = db.get_batch(request.query_params.get("batch") or None)
    return _page(request, "assistant.html", {
        "batch": batch, "ai": settings_store.ai_view(), "text": "", "proposal": None,
        "draft": None, "error": "", "drafts": db.list_assistant_drafts(6),
    })


@app.post("/app/assistant", response_class=HTMLResponse)
def assistant_run(request: Request, text: str = Form(""), batch_id: str = Form("")):
    batch = db.get_batch(batch_id or None)
    ai = settings_store.ai_view()
    context = {"batch": batch, "ai": ai, "text": text, "proposal": None, "draft": None,
               "error": "", "drafts": db.list_assistant_drafts(6)}
    config = settings_store.ai_config()
    if config is None:
        context["error"] = "尚未保存完整的 Base URL、模型名和 Key；请先到模型设置，或直接手填站点。"
        return _page(request, "assistant.html", context)
    try:
        draft = generate_draft(text, build_model_client(config), FIELDS, config["model"])
        draft["draft_id"] = db.save_assistant_draft("stop", text, draft["fields"], config["model"])
        context["proposal"] = draft
        context["draft"] = draft
        context["drafts"] = db.list_assistant_drafts(6)
    except (SettingsError, ModelError) as exc:
        context["error"] = exc.message if isinstance(exc, ModelError) else str(exc)
    return _page(request, "assistant.html", context)


@app.get("/app/me", response_class=HTMLResponse)
def me(request: Request):
    return _page(request, "me.html", {"settings": load_settings()})


def _review_page(
    request: Request,
    *,
    review: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
    ai: dict[str, Any] | None = None,
    error: str = "",
    memo_body: str = "",
    conflict: dict[str, Any] | None = None,
    saved: bool = False,
    status_code: int = 200,
):
    return TEMPLATES.TemplateResponse(
        request,
        "ai_review.html",
        {
            "ai": ai or settings_store.ai_view(),
            "review": review,
            "detail": detail,
            "error": error,
            "memo_body": memo_body,
            "conflict": conflict,
            "saved": saved,
            "destination": review_task.destination_label(settings_store.ai_config() or {}),
        },
        status_code=status_code,
    )


def _source_token(detail: dict[str, Any]) -> str:
    revision = detail.get("revision") or {}
    return str(revision.get("id") or revision.get("created_at") or detail.get("batch", {}).get("id") or "")


def _drive_task(state: dict[str, Any], detail: dict[str, Any], config: dict[str, str]) -> dict[str, Any]:
    state = review_task.drive(state, detail, build_model_client(config), config,
                              lambda st, expected: review_task.save_task(st, expected))
    expected = int(state["version"])
    state["version"] = expected + 1
    if state["status"] == "done" and not state.get("review_id"):
        state["result"]["review_id"] = f"review-{state['task_id']}"
        state["review_id"] = db.save_review(state["result"])
    review_task.save_task(state, expected)
    return state


def _load_review(review_id: str) -> dict[str, Any]:
    record = db.get_review(review_id)
    if record is None:
        raise NotFound("复核记录不存在")
    return record


@app.get("/app/batches/{batch_id}/ai-review", response_class=HTMLResponse)
def review_consent(request: Request, batch_id: str):
    detail = service.batch_detail(batch_id)
    if detail is None:
        return _page(request, "404.html", {"message": "派发批次不存在"}, 404)
    return _review_page(request, detail=detail)


@app.post("/app/batches/{batch_id}/ai-review", response_class=HTMLResponse)
def review_run(request: Request, batch_id: str, confirm: str = Form(""), config_fingerprint: str = Form("")):
    ai = settings_store.ai_view()
    detail = service.batch_detail(batch_id)
    if detail is None:
        return _page(request, "404.html", {"message": "派发批次不存在"}, 404)
    if confirm != "yes":
        return _review_page(
            request, detail=detail, ai=ai, error="请先核对发送范围并勾选确认，再发送给模型。"
        )
    config = settings_store.ai_config()
    if config is None or config_fingerprint != review_task.config_fingerprint(config):
        return PlainTextResponse("确认页已过期；请重新打开确认页后再发送。", status_code=409)
    if config is None:
        return _review_page(
            request, detail=detail, ai=ai, error="尚未保存完整的 Base URL、模型名和 Key。"
        )
    token = _source_token(detail)
    state = review_task.new_task(detail["batch"], config, f"review:{batch_id}:{token}", token)
    state, _created = review_task.create_task(state)
    if state["status"] == "done" and state.get("review_id"):
        return RedirectResponse(f"/app/reviews/{state['review_id']}", status_code=303)
    state = _drive_task(state, detail, config)
    if state["status"] == "done" and state.get("review_id"):
        return RedirectResponse(f"/app/reviews/{state['review_id']}", status_code=303)
    return RedirectResponse(f"/app/review-tasks/{state['task_id']}", status_code=303)


@app.get("/app/review-tasks/{task_id}", response_class=HTMLResponse)
def review_task_page(request: Request, task_id: str):
    state = review_task.get_task(task_id)
    if state is None:
        return _page(request, "404.html", {"message": "复核任务不存在"}, 404)
    return TEMPLATES.TemplateResponse(request, "review_task.html", {
        "task": state, "detail": service.batch_detail(str(state.get("run_id", ""))),
        "ai": settings_store.ai_view(), "error": "",
        "destination": state.get("destination", ""),
    })

@app.post("/app/review-tasks/{task_id}/advance")
def review_task_advance(request: Request, task_id: str):
    state = review_task.get_task(task_id)
    if state is None:
        return RedirectResponse("/app", status_code=303)
    detail = service.batch_detail(str(state.get("run_id", "")))
    config = settings_store.ai_config()
    if detail is None or config is None:
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if state["status"] in ("done", "cancelled"):
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if state["source_version"] != _source_token(detail):
        expected = int(state["version"])
        state["version"] = expected + 1
        state["status"] = "stale"
        state["last_error"] = "源路线版本在任务开始后发生变化；请重新发起复核"
        review_task.save_task(state, expected)
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if state["status"] in ("paused", "failed"):
        expected = int(state["version"])
        state["version"] = expected + 1
        state["status"] = "running"
        state["last_error"] = ""
        state["deadline_at"] = (datetime.now(timezone.utc) + review_task.TASK_TTL).isoformat()
        review_task.save_task(state, expected)
    state = _drive_task(state, detail, config)
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)

@app.post("/app/review-tasks/{task_id}/cancel")
def review_task_cancel(request: Request, task_id: str):
    state = review_task.get_task(task_id)
    if state is not None:
        try:
            review_task.cancel_task(state, int(state["version"]))
        except review_task.TaskConflict:
            pass
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)

@app.post("/app/review-tasks/{task_id}/resume")
def review_task_resume(request: Request, task_id: str):
    state = review_task.get_task(task_id)
    if state is None:
        return RedirectResponse("/app", status_code=303)
    config = settings_store.ai_config()
    if config is None:
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if review_task.config_fingerprint(config) != state["config_fingerprint"]:
        return TEMPLATES.TemplateResponse(request, "review_task.html", {
            "task": state, "detail": service.batch_detail(str(state.get("run_id", ""))),
            "ai": settings_store.ai_view(),
            "error": "模型目的地或模型名已改变；请确认新目的地后再继续。",
            "destination": state.get("destination", ""),
        }, status_code=409)
    expected = int(state["version"])
    state["version"] = expected + 1
    state["status"] = "running"
    state["last_error"] = ""
    state["deadline_at"] = (datetime.now(timezone.utc) + review_task.TASK_TTL).isoformat()
    review_task.save_task(state, expected)
    detail = service.batch_detail(str(state.get("run_id", "")))
    if detail is not None:
        state = _drive_task(state, detail, config)
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)

@app.post("/app/review-tasks/{task_id}/reconfirm")
def review_task_reconfirm(request: Request, task_id: str, config_fingerprint: str = Form("")):
    state = review_task.get_task(task_id)
    if state is None:
        return RedirectResponse("/app", status_code=303)
    config = settings_store.ai_config()
    if config is None:
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    state["config_fingerprint"] = review_task.config_fingerprint(config)
    state["destination"] = review_task.destination_label(config)
    state["model_label"] = config["model"]
    if state["status"] != "config_changed":
        return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)
    if config_fingerprint != review_task.config_fingerprint(config):
        return PlainTextResponse("确认页已过期；请重新打开任务页后再确认。", status_code=409)
    expected = int(state["version"])
    state["version"] = expected + 1
    state["status"] = "running"
    state["last_error"] = ""
    state["deadline_at"] = (datetime.now(timezone.utc) + review_task.TASK_TTL).isoformat()
    review_task.save_task(state, expected)
    return RedirectResponse(f"/app/review-tasks/{task_id}", status_code=303)


@app.get("/app/reviews/{review_id}.md")
def review_export_md(request: Request, review_id: str):
    try:
        record = _load_review(review_id)
    except NotFound:
        return _page(request, "404.html", {"message": "复核记录不存在"}, 404)
    return PlainTextResponse(review_markdown(record), media_type="text/markdown; charset=utf-8")


@app.get("/app/reviews/{review_id}", response_class=HTMLResponse)
def review_result(request: Request, review_id: str, saved: int = 0):
    try:
        record = _load_review(review_id)
    except NotFound:
        return _page(request, "404.html", {"message": "复核记录不存在"}, 404)
    return _review_page(request, review=record, saved=bool(saved))


@app.post("/app/reviews/{review_id}/memo", response_class=HTMLResponse)
def review_save_memo(
    request: Request,
    review_id: str,
    memo_body: str = Form(""),
    revision: int = Form(0),
):
    try:
        record = _load_review(review_id)
    except NotFound:
        return _page(request, "404.html", {"message": "复核记录不存在"}, 404)
    body = memo_body.strip()
    if not body:
        return _review_page(request, review=record, error="备忘录正文为空，未保存。", memo_body=body)
    try:
        db.update_review(review_id, revision, body, now_iso())
    except RevisionConflict as exc:
        current = getattr(exc, "current", revision)
        fresh = db.get_review(review_id)
        return _review_page(
            request,
            review=fresh,
            error="复核备忘录已被其他会话保存，请核对后以当前版本为准。",
            memo_body=body,
            conflict={"current": current, "submitted": revision},
            status_code=409,
        )
    fresh = db.get_review(review_id)
    return _review_page(request, review=fresh, saved=True)


@app.get("/app/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    return _page(request, "settings.html", {
        "settings": load_settings(), "ai": settings_store.ai_view(), "notice": _notice(request),
    })


@app.post("/app/settings")
def save_profile(display_name: str = Form("本机调度"), unit: str = Form("kg")):
    settings_store.save_profile(display_name, unit)
    return RedirectResponse("/app/settings?saved=1", status_code=303)


@app.get("/app/settings/ai", response_class=HTMLResponse)
def ai_settings_page(request: Request):
    return _page(request, "settings_ai.html", {
        "ai": settings_store.ai_view(), "error": "", "saved": bool(request.query_params.get("saved")),
    })


@app.post("/app/settings/ai")
def save_ai(base_url: str = Form(""), model: str = Form(""), api_key: str = Form("")):
    settings_store.save_ai(base_url, model, api_key)
    return RedirectResponse("/app/settings/ai?saved=1", status_code=303)


@app.post("/app/settings/ai/test")
def test_ai(request: Request):
    config = settings_store.ai_config()
    if config is None:
        return _page(request, "settings_ai.html", {
            "ai": settings_store.ai_view(), "error": "先保存 Base URL、模型名和 Key，再测试", "saved": False,
        })
    try:
        build_model_client(config).test_connection()
    except (ModelError, SettingsError) as exc:
        message = exc.message if isinstance(exc, ModelError) else str(exc)
        settings_store.mark_test(False, message)
        return _page(request, "settings_ai.html", {
            "ai": settings_store.ai_view(), "error": message, "saved": False,
        })
    settings_store.mark_test(True)
    return RedirectResponse("/app/settings/ai?tested=1", status_code=303)


@app.post("/app/settings/ai/delete-key")
def delete_ai_key():
    settings_store.delete_key()
    return RedirectResponse("/app/settings/ai?deleted=1", status_code=303)


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request):
    return _page(request, "help.html", {})


# ---- 旧版 CSV 兼容 -------------------------------------------------------

@app.get("/legacy", response_class=HTMLResponse)
def legacy_page(request: Request):
    return _page(request, "legacy.html", {"fields": LEGACY_FIELDS, "values": {}, "error": ""})


@app.post("/legacy/run", response_class=HTMLResponse)
async def legacy_execute(request: Request):
    form = await request.form()
    fields = {str(field["name"]): str(form.get(str(field["name"]), "")) for field in LEGACY_FIELDS}
    try:
        result = legacy_run(fields)
    except DomainError as exc:
        return _page(request, "legacy.html", {"fields": LEGACY_FIELDS, "values": fields, "error": str(exc)}, 400)
    record_id = uuid4().hex[:12]
    db.save_legacy(record_id, result.get("status", "ok"), fields, result)
    return RedirectResponse(f"/app/records/{record_id}", status_code=303)


@app.get("/app/records", response_class=HTMLResponse)
def record_list(request: Request):
    return _page(request, "records.html", {"records": db.list_legacy(40)})


@app.get("/app/records/{record_id}.csv")
def legacy_csv(record_id: str):
    rec = db.get_legacy(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    content = rec["result"].get("artifact", {}).get("content", "")
    if not content:
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=["label", "value"])
        writer.writeheader()
        writer.writerows([{"label": m["label"], "value": m["value"]} for m in rec["result"].get("metrics", [])])
        content = out.getvalue()
    return PlainTextResponse(content, media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{record_id}.csv"'})


@app.get("/app/records/{record_id}.md", response_class=PlainTextResponse)
def legacy_md(record_id: str):
    rec = db.get_legacy(record_id)
    if rec is None:
        return PlainTextResponse("记录不存在", status_code=404)
    lines = [f"# {rec['result']['title']}", "", rec["result"].get("summary", "")]
    for section in rec["result"].get("sections", []):
        lines += ["", f"## {section['heading']}"]
        if section.get("type") == "table":
            lines.append("| " + " | ".join(section["columns"]) + " |")
            lines.append("| " + " | ".join("---" for _ in section["columns"]) + " |")
            for row in section.get("rows", []):
                lines.append("| " + " | ".join(str(v) for v in row) + " |")
        elif section.get("type") == "list":
            lines += [f"- {item}" for item in section.get("items", [])]
        else:
            lines.append(str(section.get("text", "")))
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{record_id}.md"'})


@app.get("/app/records/{record_id}", response_class=HTMLResponse)
def record_detail(request: Request, record_id: str):
    rec = db.get_legacy(record_id)
    if rec is None:
        return _page(request, "404.html", {"message": "旧版记录不存在"}, 404)
    return _page(request, "record.html", {"rec": rec})


@app.get("/app/run")
def legacy_redirect():
    return RedirectResponse("/app", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def http_exception(request: Request, exc: StarletteHTTPException):
    template = {400: "400.html", 404: "404.html", 409: "409.html"}.get(exc.status_code, "404.html")
    return _page(request, template, {"message": str(exc.detail), "back": "/app"}, status_code=exc.status_code)
