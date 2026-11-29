"""Floor plan (tools/floorplan): every tracked file sits in a room, owners are real agents, and the page builds."""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "floorplan"))
import floorplan  # noqa: E402

CFG = ROOT / "tools" / "floorplan" / "plan.json"


def _data():
    return floorplan.build(ROOT, CFG, use_github=False, run_tests=False)


def test_every_tracked_file_is_in_a_room():
    notes = [w for w in _data()["warnings"] if "is in no room" in w]
    assert not notes, "add these files to a room in tools/floorplan/plan.json:\n" + "\n".join(notes)


def test_room_owners_are_agents_and_links_valid():
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    agents = {p.stem for p in (ROOT / ".claude" / "agents").glob("*.md")}
    ids = {r["id"] for r in cfg["rooms"]}
    zones = {z["id"] for z in cfg["zones"]}
    for r in cfg["rooms"]:
        assert r["zone"] in zones, r["id"]
        for a in [r.get("owner")] + r.get("shared", []):
            assert not a or a in agents, f"{r['id']}: unknown agent {a}"
    for link in cfg["links"]:
        assert link["from"] in ids and link["to"] in ids, link
    for f in cfg["features"]:
        assert f["room"] in ids and f["status"] in {"done", "in progress", "backlog"}, f


def test_page_builds(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "tools" / "floorplan" / "floorplan.py"), "--out", str(tmp_path)],
                   check=True, capture_output=True)
    page = (tmp_path / "stm-lab-floorplan.html").read_text(encoding="utf-8")
    assert "/*PLAN_DATA*/" not in page and "STM-Lab Floor Plan" in page
    data = json.loads((tmp_path / "stm-lab-floorplan.json").read_text(encoding="utf-8"))
    assert len(data["rooms"]) == len(json.loads(CFG.read_text(encoding="utf-8"))["rooms"])
