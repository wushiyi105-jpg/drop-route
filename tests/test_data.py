import csv
import hashlib
import io
import json
import zipfile

from drop_route.adapters import db
from drop_route.app import service


def test_seed_has_twelve_stops_and_one_confirmed_route():
    batch = db.get_batch("B-001")
    assert batch is not None
    assert batch["dispatch_date"] == "2026-12-01"
    stops = db.list_stops("B-001")
    assert len(stops) == 12
    revision = db.current_revision("B-001")
    assert revision["id"] == "R-003"
    assert revision["status"] == "confirmed"
    assert len(db.route_stops("R-003")) == 9
    reasons = {row["stop_id"]: row["reason_code"] for row in db.unassigned("R-003")}
    assert reasons == {"S-003": "window", "S-007": "capacity", "S-012": "oversize"}


def test_workbench_has_two_teams_and_receipt_states():
    data = service.workbench("B-001")
    assert data["totals"]["stops"] == 12
    assert data["totals"]["assigned_stops"] == 9
    assert data["totals"]["unassigned_stops"] == 3
    assert data["totals"]["delivered"] == 1
    assert data["totals"]["partial"] == 1
    assert data["totals"]["rescheduled"] == 1
    assert len(data["teams"]) == 2
    assert data["teams"][0]["next_stop"]["code"] == "S-011"
    assert all(team["capacity_kg"] >= team["load_kg"] for team in data["teams"])


def test_exports_are_real_and_reproducible(tmp_path):
    result = service.write_examples(tmp_path, "B-001")
    assert result["files"] == 9
    names = sorted(path.name for path in tmp_path.iterdir())
    assert names == [
        "SHA256SUMS.txt", "batch-manifest.json", "check.json", "receipts.csv",
        "route-pack.zip", "route-plan.csv", "route-plan.md", "team-T-01.md", "team-T-02.md",
    ]
    check = json.loads((tmp_path / "check.json").read_text("utf-8"))
    assert check["assigned"] == 9
    assert check["unassigned"] == 3
    assert check["unassigned_reasons"]["S-012"] == "oversize"
    plan = (tmp_path / "route-plan.csv").read_text("utf-8")
    rows = list(csv.DictReader(io.StringIO(plan)))
    assert len(rows) == 12
    assert any(row["team"] == "T-01" and row["sequence"] == "1" for row in rows)
    assert "未排" in plan
    assert "021-****" in plan
    assert "13800001001" not in plan
    archive = zipfile.ZipFile(tmp_path / "route-pack.zip")
    assert len(archive.namelist()) == 8
    assert "route-plan.csv" in archive.namelist()


def test_export_files_match_checksums():
    files = service.export_files("B-001")
    sums = files["SHA256SUMS.txt"].decode("utf-8").splitlines()
    assert len(sums) == 7
    for line in sums:
        digest, name = line.split("  ", 1)
        assert hashlib.sha256(files[name]).hexdigest() == digest
    zip_digest = hashlib.sha256(files["route-pack.zip"]).hexdigest()
    assert len(zip_digest) == 64


def test_stop_detail_and_route_detail_keep_masked_contact():
    detail = service.stop_detail("S-001")
    assert detail["stop"]["state"] == "delivered"
    assert detail["stop"]["receipt"]["delivered_kg"] == 110
    route = service.route_detail("R-003")
    assert route["totals"]["assigned_stops"] == 9
    assert route["teams"][0]["path"].startswith("M ")
    assert route["unassigned"][0]["reason"]["reason_code"] == "window"
    assert "13800001001" not in json.dumps(detail, ensure_ascii=False)
