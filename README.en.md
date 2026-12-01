# Drop Route

# Drop Route

**Delivery routing for community supply batches. Turn stops, time windows and van capacity into a route the team can actually drive; stops that do not fit are left off with a written reason.**

Drop Route handles one concrete moment: which stop this team reaches first today, when it arrives, and how much load remains. The input is a real stop list; the output is a route sheet, a driver page, delivery receipts and a reproducible batch pack.

## What the seed data contains

- Batch `B-001` / `DR-261201`, "Winter Supplies Batch 12", dispatch date `2026-12-01`, depot `城南仓`.
- 12 stops and 2 teams: `T-01 河东队` (van, 480 kg, 08:00–13:30) and `T-02 河西队` (box truck, 420 kg, 09:00–16:30).
- Result: **9 stops assigned, 3 unassigned**; 855 kg assigned out of 1450 kg total demand. Current confirmed revision is `R-003`; `R-002` is superseded.
- Unassigned reasons differ: `S-003` misses its 10:30 window, `S-007` has 35 kg that neither vehicle can take, `S-012` is a single 490 kg stop above the 480 kg vehicle limit.
- Three seed receipts: `S-001` delivered 110 kg, `S-002` partial 80/90 kg, `S-004` rescheduled to `2026-12-02 09:00–11:00`.

The UI, CLI, `examples/` and `/health` all read the same database result.

## Run

```powershell
uv sync --locked --default-index https://pypi.org/simple
uv run python -m drop_route seed --reset
uv run python -m drop_route web --port 8000
```

Open `http://127.0.0.1:8000`.

- Database: `data/drop-route.db`; override with `DROP_ROUTE_DB`.
- Seed: `data/seed.json`; travel matrix: `data/travel_matrix.csv` (169 hand-maintained entries, not live navigation).
- Health: `GET /health`.
- Legacy databases with only a `records` table are stamped at `0001` and upgraded to `0002`; old records are preserved.

## Main flow

1. `/app` — today's batch summary, team cards, next stop, unassigned exceptions and receipt state.
2. `/app/batches/B-001/stops/new` — add a stop with window, demand, priority, masked contact and handling note. Invalid input returns a specific 400 and does not persist.
3. `/app/batches/B-001/plan` — plan by priority or earliest window. A new revision is written; the confirmed revision is never overwritten. Stale `base_revision` returns 409.
4. `/app/routes/R-003` — route timeline, schematic map, load after each stop, and the reason each unassigned stop did not board.
5. `/app/teams/T-01` — driver task page for mobile and print.
6. `/app/stops/{id}/receipt` and `/reschedule` — delivered / partial / failed / rescheduled, appended to receipt history.
7. `/app/exports` — route CSV/Markdown, driver sheets, receipt CSV, `check.json`, manifest, `SHA256SUMS.txt` and a deterministic ZIP.

## Real artifacts

`examples/` is generated from the current seed database:

```text
route-plan.csv      9 assigned + 3 unassigned, 15 columns, masked contacts
route-plan.md       route narrative, both team timelines, unassigned reasons
receipts.csv        3 receipts
team-T-01.md        driver sheet
team-T-02.md        driver sheet
check.json          version, counts, state distribution, unassigned reasons
batch-manifest.json batch/revision/file list and route source
SHA256SUMS.txt      SHA-256 of 7 content files
route-pack.zip      deterministic batch archive
```

Current check: `stops=12`, `teams=2`, `assigned=9`, `unassigned=3`, `assigned_kg=855`, `total_demand_kg=1450`, states `delivered=1 / partial=1 / planned=6 / rescheduled=1 / unassigned=3`.

## Rules and boundaries

- Pure routing lives in `drop_route/domain/route.py`: `HH:MM` parsing, shift/window/capacity/single-stop checks, travel matrix, priority and window strategies.
- Service time is 12 minutes per stop and loading takes 10 minutes before departure.
- Unassigned reasons are limited to `window`, `capacity`, `oversize`, `shift`, `matrix` and `unplanned`; the UI explains each and suggests reschedule, split or a larger vehicle.
- Contacts are masked on pages and in CSV/Markdown. Full contact values are not exported and are not sent to the model.
- The travel matrix is hand-maintained, not a live routing service.

## AI assistant

`/app/assistant` proposes stop fields from a delivery note. Phone numbers and emails are redacted locally before the request and again on output; every field is marked "needs review" and never writes the official route directly. `/app/settings/ai` stores an OpenAI-compatible endpoint and a Fernet-encrypted key locally; it only calls the model on "test connection". CI uses no third-party model. Real model access requires your own key.

## Engineering

FastAPI + Jinja + SQLite + SQLAlchemy + Alembic + Pydantic + Typer, Python ≥3.10.

```text
drop_route/domain/     pure routing, reasons, validation
drop_route/app/        workbench, route/team/receipt views, export, AI drafts
drop_route/ports/      model client and legacy store protocols
drop_route/adapters/   SQLAlchemy models, SQLite, OpenAI-compatible client
drop_route/iface/      FastAPI routes, product config, Fernet settings
```

```powershell
uv run ruff check .
uv run mypy drop_route
uv run pip-audit
uv run pytest --cov=drop_route --cov-report=term-missing
uv run alembic upgrade head
uv run python -m drop_route doctor
```

## Known limits

- Single-user local install; no accounts, roles or signed audit trail.
- Real model access was not verified with the developer's key; real-user, weak-network, mobile-keyboard and Safari/old-Android testing remain open.
- The travel matrix is static and does not handle live traffic.
- Images, voice and Excel imports are out of scope for this version.

## UI evidence

![Workbench 1280](assets/shots/02-workbench-1280.png)

![Route 390](assets/shots/15-route-390.png)

![Settings saved 1280](assets/shots/17-settings-1280-saved.png)

![Mobile settings saved 390](assets/shots/19-settings-390-saved.png)

25 screenshots cover the landing page, workbench, batch, route, unassigned stop, receipts, exports, assistant, model settings, 404, a real 409 at 1280/768/390/360, and the settings save/refresh flow. `POST /app/settings` returns 303 to `?saved=1`; a `role="status"` banner shows `设置已保存。`, disappears after a query-string-free refresh, and the display name/unit persist. `scrollWidth == innerWidth` at all widths; the route table scrolls inside its container on mobile with a visible hint. `assets/demo.gif` is a real 390×844 browser flow (workbench → batch → batch detail → T-01 driver page).

## Author

Dazhao · GitHub [@wushiyi105-jpg](https://github.com/wushiyi105-jpg) · 17382987315

## License

MIT.
