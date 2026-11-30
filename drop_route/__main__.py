"""CLI：python -m drop_route web / seed / export / doctor / summary."""
from __future__ import annotations

import json
from pathlib import Path

import typer
import uvicorn

from drop_route.adapters import db
from drop_route.app import service
from drop_route.domain.route import load_matrix
from drop_route.iface.config import PRODUCT

app = typer.Typer(help="Drop Route：社区物资派发路线")


@app.command()
def web(host: str = "127.0.0.1", port: int = 8000) -> None:
    """启动 Web 工作台。"""
    db.init_db()
    uvicorn.run("drop_route.iface.web:app", host=host, port=port, reload=False)


@app.command()
def seed(reset: bool = typer.Option(False, "--reset", help="清空当前库并用 data/seed.json 重建")) -> None:
    """初始化种子；--reset 会删除当前库里的业务表。"""
    if reset:
        db.reset_and_seed()
        typer.echo("seed reset: ok")
        return
    db.init_db()
    typer.echo("seed: ok")


@app.command()
def summary() -> None:
    """输出当前批次的路线摘要。"""
    data = service.workbench()
    typer.echo(data.get("summary", "没有数据"))
    for team in data.get("teams", []):
        next_stop = team.get("next_stop")
        next_text = f"{next_stop['code']} {next_stop['name']} {next_stop['planned_arrival']}" if next_stop else "无待送站点"
        typer.echo(f"{team['team_code']} {team['team_name']} {team['load_kg']}/{team['capacity_kg']}kg 下一站 {next_text}")


@app.command()
def export(out: str = typer.Option("examples", help="导出目录")) -> None:
    """导出当前路线版本的真实 CSV/Markdown/JSON/ZIP。"""
    result = service.write_examples(out)
    typer.echo(json.dumps(result, ensure_ascii=False))


@app.command()
def doctor() -> None:
    """检查数据库、种子和时长矩阵。"""
    db.init_db()
    batch = db.get_batch()
    if batch is None:
        raise typer.Exit(code=1)
    with open(Path("data/travel_matrix.csv"), encoding="utf-8", newline="") as handle:
        import csv
        matrix = load_matrix(list(csv.DictReader(handle)))
    if not matrix:
        raise typer.Exit(code=1)
    typer.echo(f"version={PRODUCT['version']} status=ok batch={batch['code']} matrix={len(matrix)}")


@app.command()
def demo(as_json: bool = False) -> None:
    """输出种子批次的摘要。"""
    data = service.workbench()
    if as_json:
        typer.echo(json.dumps({"summary": data.get("summary"), "totals": data.get("totals")}, ensure_ascii=False, indent=2))
        return
    typer.echo(data.get("summary", "没有数据"))


if __name__ == "__main__":
    app()
