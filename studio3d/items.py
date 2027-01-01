"""Everything printed, item by item: its revisions, their prints, and what it cost to get to the final one."""
import json
import time

from . import db


def items():
    """One per print folder of a repo, the latest printed first: a part, or a set of them. Its project is named in print.toml, or else the repo.

    The product is the revision it was marked done at, or else the newest finished one that calls itself final. Its finished prints are what the
    product cost. Every other print, and any failed one, was a test."""
    done = {(r["project_id"], r["slug"]): r for r in db.rows("select * from done")}
    prints, out = {}, {}
    for j in db.rows("""select j.id, j.revision_id, j.state, j.progress, j.message, j.created, j.ended, j.est_g, j.used_g, j.parts, s.name as spool, s.color,
                        coalesce(j.used_g, j.est_g) * s.price / s.full_g as cost from jobs j left join spools s on s.id = j.spool_id
                        where j.revision_id is not null and j.state not in ('sliced', 'slicing') order by j.created, j.id"""):
        j["parts"] = [{"name": p["name"], "copies": p.get("count", 1)} for p in json.loads(j["parts"])]
        prints.setdefault(j["revision_id"], []).append(j)
    for r in db.rows("select r.*, p.name as project from revisions r join projects p on p.id = r.project_id order by r.revision"):
        m = json.loads(r["manifest"])
        i = out.setdefault((r["project_id"], r["slug"]), {"project_id": r["project_id"], "project": r["project"], "slug": r["slug"], "revisions": []})
        i["title"], i["group"], i["parts"] = m["title"], m.get("project") or r["project"], [p["name"] for p in m["parts"]]         # as the newest revision has them
        i["revisions"].append({"id": r["id"], "revision": r["revision"], "state": r["state"], "kind": m["kind"], "material": m["material"], "notes": m["notes"], "found": r["found"],
                               "parts": [{"name": p["name"], "sha": p["sha"]} for p in m["parts"]], "prints": prints.get(r["id"], [])})
    for key, i in out.items():
        revs, d = i["revisions"], done.get(key)
        finished = lambda r: any(p["state"] == "finished" for p in r["prints"])
        i["done"] = bool(d) and not any(r["revision"] > d["revision"] and r["state"] != "skipped" for r in revs)       # a newer revision opens it again
        i["product"] = d["revision"] if i["done"] else max((r["revision"] for r in revs if r["kind"] == "final" and finished(r)), default=None)
        i["test"], i["final"] = ({"prints": 0, "grams": 0, "cost": 0, "copies": 0} for _ in range(2))
        i["unpriced"] = False                    # whether a print's cost isn't known
        for r in revs:
            r["product"] = r["revision"] == i["product"]
            r["unknown"] = r["state"] == "printed" and not finished(r)                   # printed some other way
            for p in r["prints"]:
                if p["state"] not in ("finished", "failed") or (p["state"] == "failed" and not p["used_g"]):       # still going, or never started
                    continue
                t = i["final" if r["product"] and p["state"] == "finished" else "test"]
                t["prints"] += 1
                t["copies"] += max([x["copies"] for x in p["parts"]] or [1])
                t["grams"] += p["used_g"] or 0
                t["cost"] += p["cost"] or 0
                if p["used_g"] is None or (p["used_g"] and p["cost"] is None):
                    i["unpriced"] = True
        i["before"] = revs[0]["revision"] - 1    # how many revisions there were before the project was installed
        i["last"] = max([p["created"] for r in revs for p in r["prints"]] or [revs[-1]["found"]])
        revs.reverse()
    return sorted((i for i in out.values() if any(r["prints"] or r["state"] == "printed" for r in i["revisions"])), key=lambda i: -i["last"])


def groups():
    """The projects that have a page of their own. Their sub parts are the items whose group is their title."""
    return [{"project": p["name"], "url": p["url"].removesuffix(".git"), **a} for p in db.rows("select * from projects order by name") for a in json.loads(p["about"] or "[]")]


def mark(project_id, slug, is_done):
    """Say that an item needs no more revisions, or that it does after all."""
    db.run("delete from done where project_id=? and slug=?", project_id, slug)
    if not is_done:
        return
    r = db.row("select max(revision) as n from revisions where project_id=? and slug=? and state='printed'", project_id, slug)
    if r["n"] is None:
        raise ValueError("None of its revisions has been printed yet")
    db.run("insert into done values(?,?,?,?)", project_id, slug, r["n"], time.time())
