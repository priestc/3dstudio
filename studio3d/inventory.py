"""Things I own that can go into a 3D print: the products in smart-home's Projects zone, and what I added by hand, with how many are left."""
import re

from flask import request

from . import db, purchases

_PIECES = re.compile(r"(\d[\d,]*)\s*-?\s*(?:pcs|pieces|pack|pk|count|ct|pairs?|sets?)\b|\b(?:pack|set|box) of (\d+)", re.I)


def pieces(name):
    """How many come in one, by the product name. The last number said is the variant that was chosen."""
    found = _PIECES.findall(name)
    return max(1, int((found[-1][0] or found[-1][1]).replace(",", ""))) if found else 1


def total(name, bought):
    """Pieces bought in all. Some receipts count the pieces and others the packs: a quantity equal to the pack is pieces."""
    pack = pieces(name)
    return sum(p["quantity"] if p["quantity"] == pack else p["quantity"] * pack for p in bought)


OWN = 1_000_000             # ids from here up are things added by hand, far above smart-home's product ids


def own():
    """What was added by hand, as it has no purchase in smart-home."""
    return [{**r, "counted": bool(r["counted"]), "hidden": bool(r["hidden"]), "bought": 0, "last_bought": None, "photo": None}
            for r in db.rows("select * from objects order by name")]


def add(name, count, note, counted):
    return db.run("insert into objects(id, name, count, counted, note, hidden) select coalesce(max(id) + 1, ?), ?, ?, ?, ?, 0 from objects", OWN, name, count, counted, note)


def photo(i):
    """Where my own picture of a product is kept. It goes before smart-home's."""
    return db.HOME / "photos" / f"{int(i)}.jpg"


def everything():
    """What I added, then every product in the zone. `counted` is false while the count is only worked out from the purchases since I last counted."""
    stock = {r["product_id"]: r for r in db.rows("select * from stock")}
    out = own()
    for p in purchases.call("/api/apps/projects", scope="projects")["products"]:
        s, n = stock.get(p["id"]), total(p["name"], p["purchases"])
        out.append({"id": p["id"], "name": p["name"], "count": max(0, s["count"] + n - s["bought"]) if s else n, "counted": bool(s) and s["bought"] == n,
                    "note": s["note"] if s else "", "hidden": bool(s and s["hidden"]), "bought": n, "last_bought": max(b["date"] for b in p["purchases"]),
                    "photo": purchases.base() + p["photo"] if p["photo"] else None})
    for p in out:
        f = photo(p["id"])
        if f.exists():                       # the whole address, as other apps read it too
            p["photo"] = f"{request.url_root}api/inventory/{p['id']}/photo?v={f.stat().st_mtime_ns}"
    return out


def available():
    """What other apps get: what's there to use."""
    return [{k: v for k, v in p.items() if k not in ("hidden", "bought")} for p in everything() if p["count"] and not p["hidden"]]
