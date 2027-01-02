import base64
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

os.environ["STUDIO3D_HOME"] = tempfile.mkdtemp()
import pytest

from studio3d import camera, db, inventory, printer as pr, projects, purchases, slicer, web

SER = "0123"
IDLE = {"command": "push_status", "gcode_state": "IDLE", "subtask_name": "old", "fun": "0", "ams": {"ams": [
    {"id": "0", "info": "1003", "tray": [{"id": "0", "tray_type": "PLA", "tray_color": "AABBCCFF"}, {"id": "1", "tray_type": "PETG", "tray_color": "112233FF"}]},
    {"id": "128", "info": "1104", "tray": [{"id": "0"}]}]}, "vir_slot": [{"id": "254"}, {"id": "255", "tray_type": "TPU", "tray_color": "000000FF"}]}


def box(x, y, z, order=1):
    v = [(a, b, c) for a in (0, x) for b in (0, y) for c in (0, z)]
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)][::order]
    return b"\0" * 80 + struct.pack("<I", 12) + b"".join(struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0) for a, b, c in f)


class Repo:
    def __init__(self, path):
        self.path = path
        (path / "stl").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=self.path, check=True)

    def push(self, rev, parts, extra=""):
        d = self.path / "3d_prints/thing"
        d.mkdir(parents=True, exist_ok=True)
        t = f'title="Thing"\nrevision={rev}\nmaterial="PLA"\n{extra}\n'
        for name, (data, since) in parts.items():
            (self.path / f"stl/{name}.stl").write_bytes(data)
            t += f'[[parts]]\nname="{name}"\nfile="../../stl/{name}.stl"\nsince={since}\n'
        (d / "print.toml").write_text(t)
        self.git("add", "-A")
        self.git("commit", "-qm", f"r{rev}")


@pytest.fixture
def http(tmp_path, monkeypatch):
    for n in ("HOME", "BLOBS", "REPOS", "JOBS"):
        monkeypatch.setattr(db, n, tmp_path / "data" / {"HOME": ""}.get(n, n))
    db.init()
    db.set_setting("allow_local", "1")
    web.printer.data, web.printer.matched, web.printer.connected, web.printer.error, web.printer.sent = {}, {}, True, None, []
    monkeypatch.setattr(web.printer, "send", web.printer.sent.append)
    monkeypatch.setattr(pr, "upload", lambda *a: None)
    web.printer.report(dict(IDLE))
    return web.app.test_client()


def latest():
    return {p["name"]: p["needed"] for p in projects.needed(db.row("select * from revisions order by id desc"))["parts"]}


def until(f):
    end = time.time() + 5
    while not f():
        assert time.time() < end
        time.sleep(0.02)


def printing(http, rev=None):
    """Install a repo, slice its revision, and start it."""
    r = db.row("select * from revisions where state='new' order by id desc")
    sp = db.spools()[0]["id"] if db.spools() else http.post("/api/spools", json={"name": "brown", "preset": "Generic PLA", "color": "#7a4a2b", "left": 500, "slot": "0"}).json["id"]
    want = {k: 1 for k, v in latest().items() if v}
    got = http.post(f"/api/revisions/{r['id']}/slice", json={"parts": want, "spool": sp})
    assert got.status_code == 200, got.json
    assert http.post(f"/api/jobs/{got.json['id']}/print", json={}).status_code == 400            # bed not checked
    a = http.post(f"/api/jobs/{got.json['id']}/print", json={"bed_clear": True})
    assert a.status_code == 200, a.json
    until(lambda: web.printer.sent)
    cmd = web.printer.sent.pop()["print"]
    web.printer.report({"gcode_state": "RUNNING", "subtask_name": cmd["subtask_name"], "mc_percent": 0})
    for t in [t for t in threading.enumerate() if "_send" in t.name]:
        t.join(3)
    return got.json, cmd


def test_unprinted_revision_numbers_can_be_used_again(http, tmp_path):
    repo = Repo(tmp_path / "proj")
    states = lambda: [(r["revision"], r["state"]) for r in db.rows("select * from revisions order by revision")]
    error = lambda: db.row("select error from projects")["error"]
    repo.push(1, {"a": (box(20, 20, 5), 1)})
    http.post("/api/projects", json={"url": f"file://{repo.path}"})
    for rev in (2, 3):
        repo.push(rev, {"a": (box(20, 20, 5 + rev), rev)})
        projects.check(1)
    sp = http.post("/api/spools", json={"name": "brown", "preset": "Generic PLA", "color": "#7a4a2b", "left": 500, "slot": "0"}).json["id"]
    r = db.row("select id from revisions where state='new'")
    assert http.post(f"/api/revisions/{r['id']}/slice", json={"parts": {"a": 1}, "spool": sp}).status_code == 200      # only a plan
    repo.push(1, {"a": (box(20, 20, 9), 1), "b": (box(5, 5, 5), 1)})     # nothing was printed: back to 1, with the new shapes
    projects.check(1)
    assert states() == [(1, "new")] and latest() == {"a": True, "b": True} and error() is None
    assert not db.rows("select * from jobs") and not list(db.JOBS.glob("*.3mf"))
    printing(http)
    web.printer.report({"gcode_state": "FAILED"})
    repo.push(2, {"a": (box(20, 20, 8), 2)})
    projects.check(1)
    repo.push(1, {"a": (box(20, 20, 9), 1), "b": (box(5, 5, 5), 1)})     # 1 failed and 2 was never printed: 1 is offered again
    projects.check(1)
    assert states() == [(1, "new")] and error() is None
    repo.push(2, {"a": (box(20, 20, 8), 2)})
    projects.check(1)
    printing(http)
    web.printer.report({"gcode_state": "FINISH"})
    repo.push(1, {"a": (box(20, 20, 7), 1)})                             # 2 was printed: that can't be undone
    projects.check(1)
    assert states() == [(1, "replaced"), (2, "printed")] and "went back from 2 to 1" in error()


def test_shape_id():
    assert projects.shape_id(box(1, 2, 3)) == projects.shape_id(box(1, 2, 3, -1)) != projects.shape_id(box(1, 2, 4))


def test_revisions_offer_only_changed_parts(http, tmp_path):
    repo = Repo(tmp_path / "proj")
    repo.push(3, {"a": (box(20, 20, 5), 3), "b": (box(9, 20, 5), 2)})
    assert http.post("/api/projects", json={"url": f"file://{repo.path}"}).status_code == 200
    assert latest() == {"a": True, "b": False}                       # b was printed before this app came along
    plan, cmd = printing(http)
    assert 0.5 < plan["grams"] < 20 and cmd["ams_mapping"] == [0] and cmd["ams_mapping2"] == [{"ams_id": 0, "slot_id": 0}] and cmd["use_ams"] is True
    web.printer.report({"mc_percent": 60})
    assert db.row("select state from revisions")["state"] == "printing"
    web.printer.report({"gcode_state": "FINISH", "mc_percent": 100})
    web.printer.report({"gcode_state": "FINISH"})
    j = db.row("select * from jobs")
    assert j["state"] == "finished" and j["used_g"] == plan["grams"] and db.spools()[0]["left_g"] == round(500 - plan["grams"], 1)
    pid = db.row("select id from projects")["id"]
    repo.push(4, {"a": (box(20, 20, 5, -1), 4), "b": (box(9, 20, 6), 4)})
    projects.check(pid)
    assert latest() == {"a": False, "b": True}                       # a's file changed, but not its shape
    # b's print fails halfway: half the filament, and b is still needed, also in the next revision
    plan, cmd = printing(http)
    web.printer.report({"mc_percent": 50})
    web.printer.report({"gcode_state": "FAILED"})
    j = db.row("select * from jobs order by id desc")
    assert j["state"] == "failed" and j["used_g"] == pytest.approx(plan["grams"] / 2, abs=.01)
    assert db.row("select state from revisions where revision=4")["state"] == "new"
    repo.push(5, {"a": (box(21, 20, 5), 5), "b": (box(9, 20, 6), 4)})
    projects.check(pid)
    assert latest() == {"a": True, "b": True}
    assert db.row("select state from revisions where revision=4")["state"] == "replaced"
    # correcting the grams replaces the count, it doesn't add to it
    before = db.spools()[0]["left_g"]
    assert http.post(f"/api/jobs/{j['id']}/usage", json={"spool": 1, "grams": j["used_g"] + 10}).status_code == 200
    assert db.spools()[0]["left_g"] == pytest.approx(before - 10, abs=.11)
    # editing a spool on a page that is out of date keeps what was used since
    left, edit = db.spools()[0]["left_g"], {"name": "brown", "preset": "Generic PLA", "color": "#7a4a2b", "slot": "0"}
    http.put("/api/spools/1", json=edit | {"was": 500, "left": 500})
    assert db.spools()[0]["left_g"] == left
    http.put("/api/spools/1", json=edit | {"was": 500, "left": 480})
    assert db.spools()[0]["left_g"] == pytest.approx(left - 20)


def test_bad_manifests(http, tmp_path):
    repo = Repo(tmp_path / "proj")
    repo.push(1, {"a": (box(1, 1, 1), 1)})
    f = repo.path / "3d_prints/thing/print.toml"
    good = f.read_text()
    for a, b, msg in (("../../stl/a.stl", "../../../../../../etc/hosts", "outside"), ("a.stl", "z.stl", "not in the repo"), ("revision=1", "revision=true", "whole number"), ("since=1", "since=2", "since"),
                      ("[[parts]]", "[settings]\nspeed=3\n[[parts]]", "unknown settings"), ("title", "[title", "print.toml")):
        f.write_text(good.replace(a, b, 1))
        with pytest.raises(projects.ManifestError, match=msg.replace("[", r"\[")):
            projects.read_manifest(f, repo.path)
    for url in ("--upload-pack=x", "ssh://x/y", "priestc", "https://x/$(y)"):
        assert http.post("/api/projects", json={"url": url}).status_code == 400


def test_slots_and_merging(http):
    s = {x["id"]: x for x in web.printer.slots()}
    assert [s[i]["nozzle"] for i in (0, 1, 128, 254, 255)] == [2, 2, 1, 1, 2] and s[1]["material"] == "PETG" and s[1]["color"] == "#112233"
    web.printer.report({"ams": {"ams": [{"id": "0", "tray": [{"id": "1"}]}]}})             # slot 2 emptied, nothing else changed
    s = {x["id"]: x for x in web.printer.slots()}
    assert s[1]["material"] == "" and s[0]["material"] == "PLA" and s[1]["nozzle"] == 2 and 128 in s


def test_spools_are_matched_to_slots(http):
    add = lambda name, preset, color: http.post("/api/spools", json={"name": name, "preset": preset, "color": color, "left": 500}).json["id"]
    where = lambda: {s["name"]: s["slot"] for s in db.spools()}
    unknown = lambda: [s["id"] for s in http.get("/api/state").json["unknown"]]
    add("PLA black", "Generic PLA", "#1b1b1b"), add("PLA red", "Generic PLA", "#dd2629"), add("PLA-CF black", "Generic PLA-CF", "#1b1b1b")
    fast, tpu = add("fast PLA black", "Generic PLA High Speed", "#1b1b1b"), add("TPU green", "Generic TPU", "#7cc79a")
    tray = lambda i, t, c: web.printer.report({"ams": {"ams": [{"id": "0", "tray": [{"id": str(i), "tray_type": t, "tray_color": c}]}]}})
    tray(0, "PLA", "E02020FF")
    assert where()["PLA red"] == "0"                                    # the only red one
    tray(1, "PLA-CF", "000000FF")
    assert where()["PLA-CF black"] == "1"
    tray(2, "PLA", "000000FF")
    assert 2 in unknown() and where()["PLA black"] is None              # two fit, so it asks
    assert where()["TPU green"] is None and 255 in unknown()            # the printer says black
    assert http.post(f"/api/spools/{fast}/slot", json={"slot": 2}).status_code == 200 and http.post(f"/api/spools/{tpu}/slot", json={"slot": 255}).status_code == 200
    assert unknown() == [] and where()["fast PLA black"] == "2" and where()["TPU green"] == "255"
    assert http.post(f"/api/spools/{tpu}/slot", json={"slot": 99}).status_code == 400
    tray(0, "PETG", "E02020FF")
    assert unknown() == [0]
    add("PETG black", "Generic PETG", "#1b1b1b"), add("PETG coffee brown", "Generic PETG", "#4d3224")
    tray(3, "PETG", "161616FF")
    assert where()["PETG black"] == "3" and where()["PETG coffee brown"] is None


def test_external_and_refusals(http, tmp_path):
    repo = Repo(tmp_path / "proj")
    repo.push(1, {"a": (box(20, 20, 5), 1)})
    http.post("/api/projects", json={"url": f"file://{repo.path}"})
    sp = http.post("/api/spools", json={"name": "x", "preset": "Generic PETG", "color": "#000000", "left": 500, "slot": "254"}).json["id"]
    j = http.post("/api/revisions/1/slice", json={"parts": {"a": 2}, "spool": sp}).json["id"]
    go = lambda: http.post(f"/api/jobs/{j}/print", json={"bed_clear": True})
    web.printer.report({"fun": "20000000"})
    assert "Developer Mode" in go().json["error"]
    web.printer.report({"fun": "0", "gcode_state": "RUNNING", "subtask_name": "other", "subtask_id": "7"})
    assert "busy" in go().json["error"]
    web.printer.report({"gcode_state": "FINISH"})
    o = db.row("select * from jobs where title='other'")
    assert o["state"] == "finished" and o["used_g"] is None                                # its grams can be filled in by hand
    web.printer.report({"vir_slot": [{"id": "254", "tray_type": "TPU", "tray_color": "000000FF"}]})
    assert "TPU" in go().json["error"]
    web.printer.report({"vir_slot": [{"id": "254", "tray_type": "PETG", "tray_color": "000000FF"}]})
    assert go().status_code == 200 and go().status_code == 400                             # never twice
    until(lambda: web.printer.sent)
    c = web.printer.sent.pop()["print"]
    assert c["use_ams"] is False and c["ams_mapping"] == [-1] and c["ams_mapping2"] == [{"ams_id": 254, "slot_id": 0}]
    web.printer.report({"command": "project_file", "result": "failed", "reason": "mqtt message verify failed"})
    until(lambda: db.row("select state from jobs where id=?", j)["state"] == "failed")
    assert "verify failed" in db.row("select message from jobs where id=?", j)["message"] and db.spools()[0]["left_g"] == 500
    assert db.row("select state from revisions")["state"] == "new"


def test_camera(http, monkeypatch):
    assert "while something is printing" in http.get("/api/camera.jpg").json["error"]
    web.printer.report({"gcode_state": "RUNNING", "subtask_name": "x", "subtask_id": "1"})
    db.set_setting("code", "s3cret")
    real = camera.command
    fake = lambda script: monkeypatch.setattr(camera, "command", lambda: ([sys.executable, "-uc", script], "address"))
    monkeypatch.setattr(web, "cam", camera.Camera())
    monkeypatch.setattr(camera, "IDLE", 1)
    fake("import sys, time\nassert sys.stdin.read() == 'address'\nfor i in range(200): sys.stdout.buffer.write(b'\\xff\\xd8%d\\xff\\xd9' % i); time.sleep(.05)")
    a = http.get("/api/camera.jpg")
    b = http.get("/api/camera.jpg?after=" + a.headers["X-Picture"])
    assert a.status_code == b.status_code == 200 and a.data != b.data and all(x.data.startswith(b"\xff\xd8") and x.data.endswith(b"\xff\xd9") for x in (a, b))
    until(lambda: not web.cam.running)                                                     # nobody is watching
    fake("import sys\nsys.exit('no route to s3cret')")
    e = http.get("/api/camera.jpg")
    assert e.status_code == 400 and "no route to ***" in e.json["error"]
    args, address = real()
    assert "s3cret" not in " ".join(args) and "s3cret" in address


def test_slicer(tmp_path):
    (tmp_path / "a.stl").write_bytes(box(30, 30, 10))
    for nozzle in (1, 2):
        out = tmp_path / f"{nozzle}.gcode.3mf"
        got = slicer.slice_parts([(tmp_path / "a.stl", "Part A", 3)], {"walls": 4, "infill": 20, "brim": 0, "layer_height": 0.24}, "Generic PLA", "#7a4a2b", nozzle, out)
        z = zipfile.ZipFile(out)
        info, cfg = z.read("Metadata/slice_info.config").decode(), json.loads(z.read("Metadata/project_settings.config"))
        assert z.testzip() is None and got["grams"] > 5 and got["seconds"] > 300 and "Metadata/plate_1.gcode" in z.namelist()
        assert 'key="printer_model_id" value="O1D"' in info and f'key="filament_maps" value="{nozzle}"' in info and info.count("<object ") == 3 and "Part_A_3" in info
        assert (cfg["wall_loops"], cfg["sparse_infill_density"], cfg["layer_height"], cfg["filament_type"]) == ("4", "20%", "0.24", ["PLA"])
    (tmp_path / "big.stl").write_bytes(box(400, 30, 10))
    with pytest.raises(slicer.SliceError):
        slicer.slice_parts([(tmp_path / "big.stl", "Big", 1)], {}, "Generic PLA", "#000000", 1, tmp_path / "x.3mf")


def test_items(http, tmp_path):
    http.post("/api/spools", json={"name": "s", "preset": "Generic PLA", "color": "#1b1b1b", "left": 1000, "slot": "0", "price": 20, "full_g": 1000})
    repo = Repo(tmp_path / "proj")
    repo.push(1, {"a": (box(20, 20, 5), 1)})
    http.post("/api/projects", json={"url": f"file://{repo.path}"})
    item = lambda: http.get("/api/items").json["items"][0]
    assert http.get("/api/items").json["items"] == [] and http.post("/api/items/1/thing/done", json={"done": True}).status_code == 400
    end = lambda cmd, **k: web.printer.report({"subtask_name": cmd["subtask_name"], **k})
    plan, cmd = printing(http)
    assert item()["test"]["prints"] == 0                                 # not while it's printing
    end(cmd, gcode_state="RUNNING", mc_percent=50)
    end(cmd, gcode_state="FAILED")
    _, cmd = printing(http)
    end(cmd, gcode_state="FINISH")
    one = plan["grams"] * .02
    i = item()
    assert i["test"]["prints"] == 2 and i["test"]["cost"] == pytest.approx(1.5 * one, abs=.001) and i["product"] is None and i["final"]["prints"] == 0
    repo.push(2, {"a": (box(20, 20, 6), 2)}, 'kind="final"')
    http.post("/api/projects/check", json={})
    plan2, cmd = printing(http)
    end(cmd, gcode_state="FINISH")
    i = item()
    assert (i["product"], i["done"], i["final"]["prints"], i["unpriced"], i["before"]) == (2, False, 1, False, 0) and [r["revision"] for r in i["revisions"]] == [2, 1]
    assert i["test"]["cost"] == pytest.approx(1.5 * one, abs=.001) and i["final"]["cost"] == pytest.approx(plan2["grams"] * .02)
    assert i["group"] == "proj" and i["parts"] == ["a"] and i["final"]["copies"] == 1
    assert http.post("/api/items/1/thing/done", json={"done": True}).status_code == 200 and item()["done"]
    assert http.get("/items").status_code == http.get("/item/proj/thing").status_code == 200
    repo.push(3, {"a": (box(20, 20, 7), 3), "b": (box(9, 9, 7), 3)}, 'kind="final"\nproject="Cart"')
    http.post("/api/projects/check", json={})
    assert not item()["done"] and item()["product"] == 2                 # a newer revision opens it again
    assert item()["group"] == "Cart" and item()["parts"] == ["a", "b"] and item()["project"] == "proj"
    r = db.row("select id from revisions where revision=3")["id"]
    got = http.post(f"/api/revisions/{r}/slice", json={"parts": {"a": 3}, "spool": 1}).json
    http.post(f"/api/jobs/{got['id']}/print", json={"bed_clear": True})
    until(lambda: web.printer.sent)
    cmd = web.printer.sent.pop()["print"]
    end(cmd, gcode_state="RUNNING", mc_percent=0)
    end(cmd, gcode_state="FINISH")
    assert item()["final"]["copies"] == 3 and item()["revisions"][0]["prints"][0]["parts"] == [{"name": "a", "copies": 3}]
    f = repo.path / "3d_prints/thing/print.toml"
    f.write_text(f.read_text() + "count=2\n")
    with pytest.raises(projects.ManifestError, match="always one"):
        projects.read_manifest(f, repo.path)


def test_clones(http, monkeypatch):
    monkeypatch.setattr(web.printer, "start", lambda: None)
    save = lambda **k: http.post("/api/settings", json={"ip": "10.0.0.2", "serial": SER, **k}).status_code
    get = lambda: http.get("/api/items").json["clones"]
    assert get() == "" and save(clones="/Users/me/My repos/") == 200 and get() == "/Users/me/My repos"
    assert save(clones="repos") == save(clones="/a/../b") == 400 and save() == 200 and get() == "/Users/me/My repos"
    assert http.get("/api/state").json["settings"]["clones"] == get() and save(clones="") == 200 and get() == ""


def test_projects(http, tmp_path):
    repo = Repo(tmp_path / "proj")
    repo.push(1, {"a": (box(20, 20, 5), 1)}, 'project="Cart"')
    d = repo.path / "3d_prints/cart"
    d.mkdir()
    def push(text):
        (d / "project.toml").write_text(text)
        repo.git("add", "-A")
        repo.git("commit", "-qm", "x")
        http.post("/api/projects/check", json={})
        return http.get("/api/items").json["projects"], db.row("select error from projects")["error"]
    http.post("/api/projects", json={"url": f"file://{repo.path}"})
    found, error = push('title="Cart"\nnotes="n"\ndesign="../../stl"')
    assert error is None and [(p["project"], p["slug"], p["title"], p["design"]) for p in found] == [("proj", "cart", "Cart", "stl")]
    assert http.get("/project/proj/cart").status_code == 200 and len(http.get("/api/state").json["revisions"]) == 1       # the project itself isn't offered
    for text, msg in (('notes="n"', "needs a title"), ('title="Cart"\ndesign="../../.."', "not a folder in the repo"), ("title=", "project.toml")):
        found, error = push(text)
        assert found == [] and error.startswith("cart: ") and msg in error


def test_spots():
    box, used = [150, 135, 200, 185], []
    assert slicer.choose_spot(box, used) == (0, 0)                      # a new plate: stay in the middle
    for _ in range(12):
        dx, dy = slicer.choose_spot(box, used)
        now = [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy]
        assert now[0] >= 50 and now[1] >= 40 and now[2] <= 300 and now[3] <= 280
        assert not any(min(now[2], u[2]) - max(now[0], u[0]) > .01 and min(now[3], u[3]) - max(now[1], u[1]) > .01 for u in used)
        used.append(now)
    assert slicer.choose_spot([20, 135, 330, 185], [[20, 135, 330, 185]])[0] == 0          # too wide to move sideways


def test_moved_prints(tmp_path):
    (tmp_path / "a.stl").write_bytes(box(40, 20, 3))
    cut = lambda preset, used: slicer.slice_parts([(tmp_path / "a.stl", "A", 2)], {"brim": 0}, preset, "#7a4a2b", 1, tmp_path / "x.gcode.3mf", [(1, "x")], used)
    first = cut("Generic PLA", [])
    second = cut("Generic PLA", [first["spot"]])
    a, b = first["spot"], second["spot"]
    assert min(a[2], b[2]) <= max(a[0], b[0]) or min(a[3], b[3]) <= max(a[1], b[1])
    assert b[2] - b[0] == pytest.approx(a[2] - a[0], abs=.2) and b[3] - b[1] == pytest.approx(a[3] - a[1], abs=.2) and second["grams"] == pytest.approx(first["grams"], abs=.1)
    code = zipfile.ZipFile(tmp_path / "x.gcode.3mf").read("Metadata/plate_1.gcode").decode()
    printed = [(float(x), float(y)) for x, y in re.findall(r"^G1 X([\d.]+) Y([\d.]+) E\d*\.\d", code[code.index("; CHANGE_LAYER"):], re.M)]
    assert len(printed) > 100 and all(b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1 for x, y in printed) and code.count("; PAUSE_PRINTING") == 1
    assert cut("Generic ASA", [first["spot"]])["spot"] == pytest.approx(a, abs=1)


def test_pauses(http, tmp_path):
    for n, z in (("a", 10), ("b", 5)):
        (tmp_path / f"{n}.stl").write_bytes(box(30, 30, z))
    out = tmp_path / "x.gcode.3mf"
    slicer.slice_parts([(tmp_path / "a.stl", "Part A", 2), (tmp_path / "b.stl", "Part B", 1)], {"walls": 4}, "Generic PETG", "#7a4a2b", 1, out, [(7.2, 'A 1/4" nut & <washer>'), (3, "Magnet"), (3, "Magnet")])
    z = zipfile.ZipFile(out)
    code, info, cfg = z.read("Metadata/plate_1.gcode").decode(), z.read("Metadata/slice_info.config").decode(), json.loads(z.read("Metadata/project_settings.config"))
    tops = [c.split("; Z_HEIGHT: ")[-1].split("\n")[0] for c in code.split("\n; PAUSE_PRINTING\nM400 U1")[:-1]]
    assert tops == ["3", "7.2"] and 'key="filament_maps" value="1"' in info and info.count("<object ") == 3 and "Part_A_2" in info
    assert (cfg["wall_loops"], cfg["filament_type"]) == ("4", ["PETG"])

    repo = Repo(tmp_path / "proj")
    repo.push(1, {"a": (box(10, 10, 10), 1)})
    f = repo.path / "3d_prints/thing/print.toml"
    good = f.read_text()
    for pause, msg in (('{at=7.3, note="x"}', "nearest ones end at 7.2 and 7.4"), ('{at=11, note="x"}', "10 mm tall"), ('{at=0.2, note="x"}', "can't pause"), ("{at=7.2}", "what to do"), ("7.2", "what to do")):
        f.write_text(good + f"pauses=[{pause}]\n")
        with pytest.raises(projects.ManifestError, match=msg):
            projects.read_manifest(f, repo.path)
    f.write_text(good)
    http.post("/api/projects", json={"url": f"file://{repo.path}"})
    r = db.row("select * from revisions")
    http.post(f"/api/revisions/{r['id']}/state", json={"state": "printed"})
    f.write_text(good + 'pauses=[{at=7.2, note="Nut"}]\n')          # also reaches a revision that was printed already
    repo.git("commit", "-qam", "pause")
    http.post("/api/projects/check", json={})
    now = db.row("select * from revisions")
    assert now["state"] == "printed" and json.loads(now["manifest"])["parts"][0]["pauses"] == [{"at": 7.2, "note": "Nut", "layer": 36}]
    assert db.row("select error from projects")["error"] is None


def test_other_sites_cannot_post(http):
    assert http.post("/api/projects/check", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert http.post("/api/projects/check", data="{}").status_code == 403
    assert http.post("/api/projects/check", json={}, headers={"Origin": "http://localhost"}).status_code == 200


@pytest.mark.parametrize("name, want", [
    ("ACME PETG Filament 1.75mm Black 1KG, 3D Printer Filament, 1kg Spool(2.2lbs)", [("Generic PETG", "#1b1b1b", 1000)]),
    ("SUNLU High Speed PETG Filament Bundle, 2kg in Total, 1kg per Spool, 2 Pack, Blue+Red", [("Generic PETG HF", "#1f5fae", 1000), ("Generic PETG HF", "#c1272d", 1000)]),
    ("SUNLU Refill PETG, reusable spools, 1kg per Spool, 4 Pack, 4 Colors, Ivory+Dark Brown+Army Green+Copper", [("Generic PETG", c, 1000) for c in ("#ece4cd", "#452d20", "#5b6040", "#b0683a")]),
    ("ACME PLA Filament 8 Color Bundle, 0.25kg per Spool, 2kg in Total, 8 Pack. (6 Regular Solid Color and 2 Transparent Color)", [("Generic PLA", "#9a9a9a", 250)] * 8),
    ("ACME PLA Filament 2 Pack Black, 2kg total", [("Generic PLA", "#1b1b1b", 1000)] * 2),
    ("eSUN PLA+ Filament, PLA Plus, Accuracy +/- 0.03mm, 1KG Spool, Dark Yellow", [("eSUN PLA+", "#d9a313", 1000)]),
    ("ACME Carbon Fiber PLA, PLA-CF Strong, Black, 1kg", [("Generic PLA-CF", "#1b1b1b", 1000)]), ("Easy PA Filament Nylon 6+66, PC Spool, 1KG, White", [("Generic PA", "#f4f4f1", 1000)]),
    ("95A TPU Transparent Green Filament, 0.5kg", [("Generic TPU", "#7cc79a", 500)]), ("Garden hose, 1kg", [])])
def test_product_names(name, want):
    got = purchases.spools(name)
    assert [(s["preset"], s["color"], s["left"]) for s in got] == want and all(s["preset"] in slicer.PRESETS for s in got)


def test_known_bundle():
    got = purchases.spools("SUNLU PLA Filament 16 Color Bundle Multicolor, 0.25kg per Spool, 4kg in Total, 16 Pack. (12 Regular Solid Color and 4 Transparent Color)")
    assert len({s["name"] for s in got}) == len({s["color"] for s in got}) == 16 and {s["left"] for s in got} == {250}
    assert sum("transparent" in s["name"] for s in got) == 4 and not any(s["unsure"] for s in got)


def test_bought(http, monkeypatch):
    buy = [{"name": "ACME PETG Filament 1kg per Spool, 2 Pack, Blue+Red", "date": "2026-01-02", "store": "Shop", "quantity": 1}, {"name": "ACME PLA Filament, 1kg, Black", "date": "2026-01-01", "store": "Shop", "quantity": 2}]
    assert http.get("/api/bought").status_code == 400
    monkeypatch.setattr(purchases, "call", lambda *a, **k: {"purchases": buy})
    db.set_setting("home_key", "k")
    got = http.get("/api/bought").json["spools"]
    assert len({s["key"] for s in got}) == 4 and "home_key" not in http.get("/api/state").get_data(as_text=True)
    assert http.post("/api/bought", json={"add": {got[0]["key"]: 640}, "gone": [got[1]["key"]]}).status_code == 200
    assert [(s["name"], s["left_g"], s["material"]) for s in db.spools()] == [("PETG blue", 640, "PETG")]
    buy.reverse()                                                    # keys don't depend on the order, nor on smart-home's own numbers
    assert [s["key"] for s in http.get("/api/bought").json["spools"]] == [s["key"] for s in got[2:]]
    assert http.post("/api/bought", json={"add": {got[0]["key"]: 1000}}).status_code == 400            # never twice
    assert http.post("/api/bought", json={"add": {got[2]["key"]: "x"}}).status_code == 400 and len(db.spools()) == 1


def test_costs(http, monkeypatch, tmp_path):
    buy = [{"name": "ACME PLA Filament 1kg per Spool, 2 Pack, Black+White", "date": "2026-01-02", "store": "Shop", "quantity": 1, "price": 24.0}]
    asked = []
    monkeypatch.setattr(purchases, "call", lambda path, *a, **k: asked.append((path, k["scope"])) or {"purchases": [dict(b) if "prices" in path else {x: b[x] for x in b if x != "price"} for b in buy]})
    db.set_setting("home_key", "k")
    got = http.get("/api/bought").json["spools"]
    http.post("/api/bought", json={"add": {got[0]["key"]: 500}})                        # half used before it was added
    http.get("/api/bought")
    assert db.spools()[0]["price"] is None and not any("prices" in p for p, _ in asked)  # not without its own key
    db.set_setting("home_prices_key", "p")
    http.get("/api/bought")
    s = db.spools()[0]
    assert (s["price"], s["full_g"], s["left_g"]) == (12, 1000, 500) and ("/api/apps/filament-prices", "filament_prices") in asked
    edit = {"name": s["name"], "preset": s["preset"], "color": s["color"], "left": 500, "was": 500, "slot": "0"}
    assert http.put(f"/api/spools/{s['id']}", json=edit).status_code == 200 and db.spools()[0]["price"] == 12
    repo = Repo(tmp_path / "proj")
    repo.push(1, {"a": (box(20, 20, 5), 1)})
    http.post("/api/projects", json={"url": f"file://{repo.path}"})
    plan, cmd = printing(http)
    assert plan["cost"] == pytest.approx(plan["grams"] * .012)
    web.printer.report({"gcode_state": "FINISH", "subtask_name": cmd["subtask_name"]})
    st = http.get("/api/state").json
    assert st["jobs"][0]["cost"] == pytest.approx(plan["cost"]) == st["month_cost"] and st["month_unpriced"] == 0
    http.put(f"/api/spools/{s['id']}", json=edit | {"left": 490, "was": 490, "price": "20", "full_g": "800"})
    assert db.spools()[0]["price"] == 20
    http.get("/api/bought")
    assert db.spools()[0]["price"] == 20                                                # typed in: left alone
    assert http.put(f"/api/spools/{s['id']}", json=edit | {"price": "x"}).status_code == 400
    free = http.post("/api/spools", json={"name": "y", "preset": "Generic PLA", "color": "#000000", "left": 100}).json["id"]
    assert db.row("select price from spools where id=?", free)["price"] is None


@pytest.mark.parametrize("name, quantities, want", [
    ("Strong Disc Magnets (5x2-50pcs)", [50], 50), ("Strong Disc Magnets (5x2-50pcs)", [2], 100), ("1/2/3/4 PCS Smart Plug 15A (3PCS Smart Plug)", [1], 3),
    ("30PCS, M3xL3xOD5 Brass Insert Nut", [1, 1], 60), ("Hook and Loop Fasteners, 5/8\", Pack of 15, White", [1], 15), ("Hex Nut 12 Count", [1], 12),
    ("Rocker Switch KCD1-5Pack", [1], 5), ("Lever-Nuts 3 Conductor 10 PK", [1], 10), ("Relay Switch, 1-Channel 16A", [2], 2), ("Washers, 1,000 pcs", [1], 1000)])
def test_pieces(name, quantities, want):
    assert inventory.total(name, [{"quantity": q} for q in quantities]) == want


def test_inventory(http, monkeypatch):
    buy = [{"date": "2026-01-02", "quantity": 1}]
    magnets = {"id": 7, "name": "Magnets 5x2, 50pcs", "photo": "/api/products/7/photo", "purchases": buy}
    assert "Connect" in http.get("/api/inventory").json["error"] and http.get("/api/inventory").status_code == 400
    monkeypatch.setattr(purchases, "call", lambda *a, **k: {"products": [magnets, {"id": 8, "name": "Multimeter", "photo": None, "purchases": buy}]})
    got = http.get("/api/inventory").json["objects"]
    assert [(p["count"], p["counted"]) for p in got] == [(50, False), (1, False)] and got[0]["photo"] == "http://smart-home.lan/api/products/7/photo"
    assert http.put("/api/inventory/7", json={"count": 46, "note": " 5 mm across ", "hidden": False}).status_code == 200
    assert http.put("/api/inventory/8", json={"count": 1, "hidden": True}).status_code == 200
    assert [(p["id"], p["count"], p["counted"], p["note"]) for p in http.get("/api/inventory").json["objects"]] == [(7, 46, True, "5 mm across")]
    assert len(http.get("/api/inventory/all").json["objects"]) == 2
    buy.append({"date": "2026-02-02", "quantity": 1})                 # bought again: on top of my count
    assert [(p["count"], p["counted"], p["last_bought"]) for p in http.get("/api/inventory").json["objects"]] == [(96, False, "2026-02-02")]
    http.put("/api/inventory/7", json={"count": 0})
    assert http.get("/api/inventory").json["objects"] == []
    assert http.put("/api/inventory/9", json={"count": 1}).status_code == 400 and http.put("/api/inventory/7", json={"count": -1}).status_code == 400


def test_inventory_added_by_hand(http, monkeypatch):
    buy = [{"date": "2026-01-02", "quantity": 1}]
    monkeypatch.setattr(purchases, "call", lambda *a, **k: {"products": [{"id": 7, "name": "Washers, 900 pcs", "photo": None, "purchases": buy}]})
    look = lambda: [(p["id"], p["name"], p["count"], p["counted"], p["note"]) for p in http.get("/api/inventory").json["objects"]]
    assert http.post("/api/inventory", json={"name": " Nuts ", "count": 140, "note": "M3: 35", "counted": False}).status_code == 200
    assert http.post("/api/inventory", json={"name": "Springs", "count": 3}).status_code == 200
    assert http.post("/api/inventory", json={"name": " ", "count": 3}).status_code == http.post("/api/inventory", json={"name": "x"}).status_code == 400
    washers = (7, "Washers, 900 pcs", 900, False, "")
    assert look() == [(1000000, "Nuts", 140, False, "M3: 35"), (1000001, "Springs", 3, True, ""), washers]
    for i in (7, 1000000):                       # a note alone doesn't make it counted
        assert http.put(f"/api/inventory/{i}", json={"note": "sizes"}).status_code == 200
    assert look()[0][2:] == (140, False, "sizes") and look()[2][2:] == (900, False, "sizes")
    assert http.put("/api/inventory/1000000", json={"count": 130, "note": "M3: 25"}).status_code == 200
    assert look()[0][2:] == (130, True, "M3: 25")
    http.put("/api/inventory/1000001", json={"count": 3, "hidden": True})
    assert len(look()) == 2 and http.put("/api/inventory/1000009", json={"count": 1}).status_code == 400


def test_inventory_photos(http, monkeypatch):
    buy = [{"date": "2026-01-02", "quantity": 1}]
    monkeypatch.setattr(purchases, "call", lambda *a, **k: {"products": [{"id": 7, "name": "Washers", "photo": "/p/7", "purchases": buy}]})
    i = http.post("/api/inventory", json={"name": "Nuts", "count": 1}).json["id"]
    photos = lambda: {p["id"]: p["photo"] for p in http.get("/api/inventory").json["objects"]}
    assert photos() == {i: None, 7: "http://smart-home.lan/p/7"} and http.get(f"/api/inventory/{i}/photo").status_code == 404
    jpeg = b"\xff\xd8\xff" + b"x" * 50
    send = lambda n, data: http.put(f"/api/inventory/{n}/photo", json={"photo": data}).status_code
    for n in (i, 7):
        assert send(n, base64.b64encode(jpeg).decode()) == 200
        assert photos()[n].startswith(f"http://localhost/api/inventory/{n}/photo?v=") and http.get(photos()[n]).data == jpeg
    for bad in ("", "not base64!", base64.b64encode(b"<svg>").decode(), base64.b64encode(jpeg + b"x" * 700_000).decode(), None):
        assert send(i, bad) == 400
    assert send(99, base64.b64encode(jpeg).decode()) == 400 and http.get(photos()[i]).data == jpeg


def test_each_access_has_its_own_key(http, monkeypatch):
    monkeypatch.setattr(purchases, "call", lambda *a, **k: {"key": "p"})
    db.set_setting("home_key", "f")
    to = http.get("/home/connect?scope=projects").headers["Location"]
    assert "scope=projects" in to and http.get("/home/connect?scope=all").status_code == 400
    http.get("/home/connect?scope=projects")
    asked = json.loads(db.setting("home_asked"))
    assert http.get(f"/home/back?state={asked['state']}&code=c").headers["Location"].endswith("/inventory") and http.get("/inventory").status_code == http.get("/filament").status_code == http.get("/print").status_code == 200
    assert (db.setting("home_key"), db.setting("home_projects_key")) == ("f", "p")
    http.post("/api/home/disconnect", json={"scope": "projects"})
    assert (db.setting("home_key"), db.setting("home_projects_key")) == ("f", "")
