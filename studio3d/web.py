"""The web page and its JSON API."""
import base64
import json
import logging
import re
import threading
import time
from urllib.parse import quote

from flask import Flask, abort, jsonify, redirect, request, send_file

from . import camera, db, inventory, items, projects, purchases, slicer
from .printer import BUSY, Printer, PrinterError, discover

log = logging.getLogger(__name__)
app = Flask(__name__)
printer = Printer()
cam = camera.Camera()
send_lock = threading.Lock()


class Problem(Exception):
    pass


@app.errorhandler(Problem)
@app.errorhandler(PrinterError)
@app.errorhandler(camera.CameraError)
@app.errorhandler(slicer.SliceError)
@app.errorhandler(purchases.HomeError)
@app.errorhandler(ValueError)
def problem(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(500)
def crashed(e):
    return jsonify(error=f"Something broke in 3D Studio: {getattr(e, 'original_exception', None) or e}"), 500


@app.before_request
def same_site():
    """Other web pages open in the browser must not be able to start a print."""
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("Origin")
        if not request.is_json or (origin and origin.split("://", 1)[-1] != request.host):
            abort(403)


def need(table, i):
    return db.row(f"select * from {table} where id=?", i) or abort(404)


def number(v, what, low=0, high=100000):
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise Problem(f"{what} must be a number") from None
    if not low <= v <= high:
        raise Problem(f"{what} must be between {low:g} and {high:g}")
    return v


@app.get("/")
@app.get("/print")
@app.get("/filament")
@app.get("/inventory")
@app.get("/items")
@app.get("/item/<project>/<slug>")
@app.get("/project/<project>/<slug>")
def page(**_):
    """One file with every page in it: it shows the one in the address."""
    r = send_file("static/index.html")
    r.headers["Cache-Control"] = "no-cache"
    return r


@app.get("/api/state")
def state():
    revs = db.rows("select r.*, p.name as project from revisions r join projects p on p.id = r.project_id order by r.found desc, r.id desc limit 60")
    for r in revs:
        r["manifest"] = projects.needed(r)
    jobs = db.rows("select j.*, s.name as spool, s.color, coalesce(j.used_g, j.est_g) * s.price / s.full_g as cost from jobs j left join spools s on s.id = j.spool_id where j.state != 'sliced' order by j.created desc, j.id desc limit 40")
    month = db.row("""select coalesce(sum(u.grams), 0) as g, coalesce(sum(u.grams * s.price / s.full_g), 0) as cost, coalesce(sum(case when s.price is null then u.grams end), 0) as unpriced
                      from usage u left join spools s on s.id = u.spool_id where u.at > ? and u.job_id is not null""", time.time() - 30 * 86400)
    return jsonify(revisions=revs, jobs=jobs, spools=db.spools(), month_g=round(month["g"]), month_cost=month["cost"], month_unpriced=round(month["unpriced"]), printer=printer.status(), unknown=printer.unknown(), presets=slicer.presets(),
                   projects=db.rows("select * from projects order by name"), home=bool(db.setting("home_key")), home_prices=bool(db.setting("home_prices_key")), home_projects=bool(db.setting("home_projects_key")), settings={"ip": db.setting("ip", ""), "serial": db.setting("serial", ""), "code_set": bool(db.setting("code")), "clones": db.setting("clones", "")})


@app.get("/api/items")
def list_items():
    return jsonify(items=items.items(), projects=items.groups(), clones=db.setting("clones", ""))


@app.post("/api/items/<int:project>/<slug>/done")
def item_done(project, slug):
    items.mark(project, slug, request.json.get("done") is True)
    return jsonify(ok=True)


@app.get("/api/camera.jpg")
def camera_picture():
    """The next picture after the one numbered `after`: the page asks for them one by one."""
    if not printer.status()["connected"] or printer.data.get("gcode_state") not in BUSY:
        raise Problem("The camera is shown while something is printing")
    n, jpeg = cam.picture(request.args.get("after", 0, int))
    return jpeg, 200, {"Content-Type": "image/jpeg", "Cache-Control": "no-store", "X-Picture": str(n)}


@app.get("/api/parts/<sha>.stl")
def part(sha):
    f = db.BLOBS / f"{sha}.stl"
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or not f.exists():
        abort(404)
    return send_file(f, mimetype="model/stl", max_age=31536000)


# ---- projects
@app.post("/api/projects")
def add_project():
    return jsonify(id=projects.install(str(request.json.get("url", ""))))


@app.post("/api/projects/check")
def check_projects():
    for p in db.rows("select id from projects"):
        projects.check(p["id"])
    return jsonify(ok=True)


@app.delete("/api/projects/<int:i>")
def drop_project(i):
    projects.remove(need("projects", i)["id"])
    return jsonify(ok=True)


# ---- revisions
@app.post("/api/revisions/<int:i>/state")
def revision_state(i):
    r, to = need("revisions", i), request.json.get("state")
    if to not in ("new", "skipped", "printed"):
        raise Problem("Unknown state")
    if r["state"] == "printing":
        raise Problem("This revision is printing now")
    if to == "printed":                          # printed some other way: its parts don't need printing again
        for p in json.loads(r["manifest"])["parts"]:
            db.run("insert or ignore into have values(?,?,?)", r["project_id"], r["slug"], p["sha"])
    db.run("update revisions set state=? where id=?", to, i)
    return jsonify(ok=True)


@app.post("/api/revisions/<int:i>/slice")
def slice_revision(i):
    r = need("revisions", i)
    if r["state"] == "printing":
        raise Problem("This revision is printing now")
    m, want = json.loads(r["manifest"]), request.json.get("parts") or {}
    spool = next((s for s in db.spools() if s["id"] == request.json.get("spool")), None)
    if not spool:
        raise Problem("Choose a spool")
    parts = [p | {"count": int(number(want[p["name"]], p["name"], 0, 200))} for p in m["parts"] if p["name"] in want]
    parts = [p for p in parts if p["count"]]
    if not parts:
        raise Problem("Choose at least one part")
    slot = printer.slot(spool["slot"]) if spool["slot"] else None
    nozzle = (slot or {}).get("nozzle") or 2
    old = db.rows("select id from jobs where state='sliced'")            # a plan nobody printed
    for j in old:
        (db.JOBS / f"{j['id']}.gcode.3mf").unlink(missing_ok=True)
        db.run("delete from jobs where id=?", j["id"])
    title = f"{m['title']} r{r['revision']}"
    jid = db.run("insert into jobs(revision_id, title, parts, spool_id, slot, state, created) values(?,?,?,?,?,'slicing',?)", i, title, json.dumps(parts), spool["id"], spool["slot"], time.time())
    # prints from before spots were kept were all in the middle
    used = [json.loads(j["spot"]) if j["spot"] else [145, 130, 205, 190] for j in
            db.rows("select spot from jobs where revision_id is not null and state in ('printing', 'finished', 'failed') and (state != 'failed' or progress > 0) order by id desc limit 100")]
    try:
        got = slicer.slice_parts([(db.BLOBS / f"{p['sha']}.stl", p["name"], p["count"]) for p in parts], m["settings"], spool["preset"], spool["color"], nozzle, db.JOBS / f"{jid}.gcode.3mf",
                                 [(q["at"], q["note"]) for p in parts for q in p.get("pauses", [])], used)
    except BaseException:
        db.run("delete from jobs where id=?", jid)
        raise
    db.run("update jobs set est_g=?, est_s=?, nozzle=?, spot=?, state='sliced' where id=?", got["grams"], got["seconds"], nozzle, json.dumps(got["spot"]), jid)
    return jsonify(id=jid, left=spool["left_g"], cost=got["grams"] * spool["price"] / spool["full_g"] if spool["price"] is not None else None, **got)


# ---- jobs
@app.get("/api/jobs/<int:i>/file")
def job_file(i):
    j, f = need("jobs", i), db.JOBS / f"{i}.gcode.3mf"
    if not f.exists():
        abort(404)
    return send_file(f, as_attachment=True, download_name=re.sub(r"[^A-Za-z0-9]+", "_", j["title"]) + ".gcode.3mf")


@app.post("/api/jobs/<int:i>/print")
def print_job(i):
    if request.json.get("bed_clear") is not True:
        raise Problem("Check that the bed is empty first")
    with send_lock:
        j = need("jobs", i)
        if j["state"] != "sliced":
            raise Problem("This print was already sent")
        printer.ready()
        spool = need("spools", j["spool_id"])
        slot = printer.slot(spool["slot"]) if spool["slot"] else None
        if not slot:
            raise Problem(f"Set where {spool['name']} is loaded, under Filament")
        if spool["slot"] != j["slot"]:
            raise Problem("The spool has moved since this was sliced. Slice it again.")
        if slot["nozzle"] is None:
            raise Problem(f"The printer hasn't said which nozzle {slot['name']} feeds")
        if slot["nozzle"] != j["nozzle"]:
            raise Problem("This was sliced for the other nozzle. Slice it again.")
        loaded = slot["material"].upper().split("-")[0].split(" ")[0]
        if loaded and loaded != spool["material"].upper().split("-")[0].split(" ")[0]:
            raise Problem(f"The printer has {slot['material']} in {slot['name']}, not {spool['material']}. Fix that on the printer or under Filament.")
        name = f"{re.sub(r'[^A-Za-z0-9]+', '_', j['title']).strip('_')}_{i}"
        db.run("update jobs set state='sending', subtask=? where id=?", name, i)
        db.run("update revisions set state='printing' where id=?", j["revision_id"])
    threading.Thread(target=_send, args=(i, name, slot), daemon=True).start()
    return jsonify(ok=True)


def _send(i, name, slot):
    try:
        printer.print_file(db.JOBS / f"{i}.gcode.3mf", f"{name}.gcode.3mf", slot, str(int(time.time() * 1000) % 2_147_483_647 or 1),
                           lambda: db.row("select state from jobs where id=?", i)["state"] != "sending")
    except PrinterError as e:
        db.drop_job(i, str(e))
    except Exception as e:
        log.exception("sending job %s", i)
        db.drop_job(i, f"Something broke in 3D Studio: {e}")


@app.post("/api/jobs/<int:i>/usage")
def job_usage(i):
    """Correct a print's filament, or fill it in for one started from Bambu Studio."""
    j, g = need("jobs", i), number(request.json.get("grams"), "Grams", 0, 10000)
    if j["state"] not in ("finished", "failed"):
        raise Problem("This print hasn't ended yet")
    s = need("spools", request.json.get("spool"))
    with db.connect() as c:
        c.execute("update jobs set used_g=?, spool_id=? where id=?", (g, s["id"], i))
        c.execute("insert into usage(spool_id, job_id, grams, note, at) values(?,?,?,?,?) on conflict(job_id) do update set spool_id=excluded.spool_id, grams=excluded.grams", (s["id"], i, g, j["title"], j["ended"]))
    return jsonify(ok=True)


# ---- filament
def spool_fields(d):
    name, preset, color = str(d.get("name", "")).strip(), str(d.get("preset", "")), str(d.get("color", ""))
    if not name:
        raise Problem("Give the spool a name")
    if preset not in slicer.presets():
        raise Problem("Choose a filament type")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise Problem("Choose a colour")
    slot = str(d.get("slot") or "") or None
    if slot and not slot.isdigit():
        raise Problem("Unknown slot")
    return name, next(m for m in ("PETG", "PLA", "TPU", "ASA", "ABS", "PA") if m in preset), preset, color, slot


def spool_price(d):
    """(price, grams) of a full spool, or neither when the price isn't known."""
    if str(d.get("price") if d.get("price") is not None else "").strip() == "":
        return None, None
    return number(d["price"], "Price", 0, 10000), number(d.get("full_g") or 1000, "Weight of a full spool", 1, 20000)


@app.post("/api/spools")
def add_spool():
    name, material, preset, color, slot = spool_fields(request.json)
    left, price = number(request.json.get("left"), "Grams left", 1, 20000), spool_price(request.json)
    if slot:
        db.run("update spools set slot=null where slot=?", slot)
    return jsonify(id=db.run("insert into spools(name, material, preset, color, net_g, slot, added, price, full_g) values(?,?,?,?,?,?,?,?,?)", name, material, preset, color, left, slot, time.time(), *price))


@app.put("/api/spools/<int:i>")
def edit_spool(i):
    need("spools", i)
    name, material, preset, color, slot = spool_fields(request.json)
    left = number(request.json.get("left"), "Grams left", 0, 20000)
    was = number(request.json.get("was"), "Grams left before", -20000, 20000)          # what the page showed: a print may have ended since
    with db.connect() as c:
        if slot:
            c.execute("update spools set slot=null where slot=? and id!=?", (slot, i))
        c.execute("update spools set name=?, material=?, preset=?, color=?, slot=? where id=?", (name, material, preset, color, slot, i))
        if "price" in request.json:
            c.execute("update spools set price=?, full_g=? where id=?", (*spool_price(request.json), i))
        if abs(was - left) > 0.05:
            c.execute("insert into usage(spool_id, grams, note, at) values(?,?,?,?)", (i, was - left, "corrected by hand", time.time()))
    return jsonify(ok=True)


@app.post("/api/spools/<int:i>/slot")
def load_spool(i):
    """Say which spool is in a slot."""
    need("spools", i)
    slot = printer.slot(request.json.get("slot"))
    if not slot:
        raise Problem("Unknown slot")
    with db.connect() as c:
        c.execute("update spools set slot=null where slot=?", (str(slot["id"]),))
        c.execute("update spools set slot=? where id=?", (str(slot["id"]), i))
    return jsonify(ok=True)


@app.delete("/api/spools/<int:i>")
def drop_spool(i):
    need("spools", i)
    db.run("update spools set archived=1, slot=null where id=?", i)
    return jsonify(ok=True)


# ---- smart-home: access to it, and filament bought
def scope(v):
    if v not in purchases.KEYS:
        raise Problem("Unknown kind of access")
    return v


@app.get("/home/connect")
def home_connect():
    return redirect(purchases.connect_url(f"{request.scheme}://{request.host}/home/back", scope(request.args.get("scope", "filament"))))


@app.get("/home/back")
def home_back():
    """smart-home sends the browser here with a one-time code."""
    try:
        got = purchases.finish(request.args.get("state"), request.args.get("code"))
    except purchases.HomeError as e:
        return redirect("/filament#problem=" + quote(str(e)))
    if got == "filament_prices":
        try:
            purchases.price_spools()
        except purchases.HomeError as e:
            return redirect("/filament#problem=" + quote(str(e)))
        return redirect("/filament")
    return redirect("/filament#bought" if got == "filament" else "/inventory")


@app.get("/api/bought")
def list_bought():
    purchases.price_spools()                     # for spools added since
    return jsonify(spools=purchases.bought())


@app.post("/api/bought")
def take_bought():
    """Add the chosen spools, and leave out the ones that are used up from now on."""
    known = {s["key"]: s for s in purchases.bought()}
    add, gone = request.json.get("add") or {}, request.json.get("gone") or []
    if any(k not in known for k in [*add, *gone]):
        raise Problem("The list has changed. Open it again.")
    left = {k: number(v, known[k]["name"], 1, 20000) for k, v in add.items()}
    with db.connect() as c:
        for k, g in left.items():
            s = known[k]
            name, material, preset, color, _ = spool_fields(s)
            sid = c.execute("insert into spools(name, material, preset, color, net_g, added) values(?,?,?,?,?,?)", (name, material, preset, color, g, time.time())).lastrowid
            c.execute("insert into bought values(?,?)", (k, sid))
        c.executemany("insert into bought values(?, null)", [(k,) for k in gone if k not in left])
    return jsonify(ok=True)


@app.post("/api/home/disconnect")
def home_disconnect():
    purchases.disconnect(scope(request.json.get("scope")))
    return jsonify(ok=True)


# ---- inventory: other apps read it here, so keep the names of its fields
@app.get("/api/inventory")
def list_inventory():
    return jsonify(objects=inventory.available())


@app.get("/api/inventory/all")
def list_all_inventory():
    return jsonify(objects=inventory.everything())


@app.post("/api/inventory")
def add_inventory():
    d = request.json
    name = str(d.get("name") or "").strip()[:200]
    if not name:
        raise Problem("Give it a name")
    i = inventory.add(name, int(number(d.get("count"), "How many you have", 0, 1000000)), str(d.get("note") or "").strip()[:500], int(d.get("counted") is not False))
    return jsonify(id=i)


@app.get("/api/inventory/<int:i>/photo")
def inventory_photo(i):
    f = inventory.photo(i)
    if not f.exists():
        abort(404)
    return send_file(f, mimetype="image/jpeg", max_age=31536000)


@app.put("/api/inventory/<int:i>/photo")
def set_inventory_photo(i):
    """A JPEG as base64. The page makes it small first, which also drops where it was taken."""
    if not any(p["id"] == i for p in inventory.everything()):
        raise Problem("That product is no longer in the inventory")
    try:
        data = base64.b64decode(str(request.json.get("photo") or ""), validate=True)
    except ValueError:
        raise Problem("The photo didn't arrive in one piece") from None
    if not data.startswith(b"\xff\xd8\xff") or len(data) > 700_000:
        raise Problem("The photo must be a JPEG of at most 700 KB")
    f = inventory.photo(i)
    f.parent.mkdir(exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(f)
    return jsonify(ok=True)


@app.put("/api/inventory/<int:i>")
def edit_inventory(i):
    p = next((p for p in inventory.everything() if p["id"] == i), None)
    if not p:
        raise Problem("That product is no longer in smart-home's Projects zone")
    note, hidden = str(request.json.get("note") or "").strip()[:500], int(request.json.get("hidden") is True)
    if "count" not in request.json:          # not counted: only what's known about it changes
        if i >= inventory.OWN:
            db.run("update objects set note=?, hidden=? where id=?", note, hidden, i)
        else:
            db.run("insert into stock values(?,0,0,?,?) on conflict(product_id) do update set note=excluded.note, hidden=excluded.hidden", i, note, hidden)
        return jsonify(ok=True)
    count = int(number(request.json["count"], "How many you have", 0, 1000000))
    if i >= inventory.OWN:
        db.run("update objects set count=?, counted=1, note=?, hidden=? where id=?", count, note, hidden, i)
    else:
        db.run("insert or replace into stock(product_id, count, bought, note, hidden) values(?,?,?,?,?)", i, count, p["bought"], note, hidden)
    return jsonify(ok=True)


# ---- settings
@app.post("/api/printer/find")
def find_printer():
    got = discover()
    if not got:
        raise Problem("No printer heard on the network. Check that it's on and connected.")
    return jsonify(got)


@app.post("/api/settings")
def save_settings():
    d = request.json
    ip, serial, code = (str(d.get(k, "")).strip() for k in ("ip", "serial", "code"))
    if not re.fullmatch(r"[\w.-]+", ip) or not re.fullmatch(r"[A-Za-z0-9]+", serial):
        raise Problem("Fill in the printer's address and serial number, or press Find")
    if code and not re.fullmatch(r"[A-Za-z0-9]{6,32}", code):
        raise Problem("The access code is the short code on the printer's LAN Only Mode screen")
    if "clones" in d:                        # where the repos are on the computer that opens the page, for its links to Claude
        clones = str(d["clones"]).strip()
        if clones and (not clones.startswith("/") or ".." in clones.split("/")):
            raise Problem("Give the whole path of the folder with your repos, starting with /")
        db.set_setting("clones", clones.rstrip("/"))
    for k, v in (("ip", ip), ("serial", serial), *([("code", code)] if code else [])):
        db.set_setting(k, v)
    printer.start()
    return jsonify(ok=True)
