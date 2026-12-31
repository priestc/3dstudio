"""Filament bought, from smart-home's purchase history: connecting to it, and turning product names into spools."""
import base64
import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from collections import Counter
from urllib.parse import urlencode

from . import db

URL = "http://smart-home.lan"
KEYS = {"filament": "home_key", "filament_prices": "home_prices_key", "projects": "home_projects_key"}            # what smart-home can give access to, and the setting its key is in

# What a colour name roughly looks like. Only a start: the real one can be set per spool.
COLORS = {
    "black": "#1b1b1b", "white": "#f4f4f1", "cold white": "#f3f6f8", "warm white": "#f3ecdc", "bone white": "#e6dfcc", "ivory": "#ece4cd", "beige": "#d9c7a5", "cream": "#efe5c8",
    "grey": "#808488", "gray": "#808488", "dark grey": "#4a4d50", "dark gray": "#4a4d50", "light grey": "#b9bdc0", "light gray": "#b9bdc0", "silver": "#b4b8bc",
    "red": "#c1272d", "dark red": "#7d1a1d", "burgundy": "#6b1a2a", "wine red": "#6e1a2b", "mahogany": "#5c2a1e", "orange": "#e8772e", "yellow": "#f2c81e", "dark yellow": "#d9a313", "gold": "#c9a03c",
    "green": "#2f8f4e", "dark green": "#1f5a38", "light green": "#8fca7c", "olive green": "#6b7040", "army green": "#5b6040", "transparent green": "#7cc79a", "mint green": "#9ed9bf",
    "blue": "#1f5fae", "dark blue": "#1c2f5c", "navy blue": "#1c2a4c", "light blue": "#7fb8e0", "sky blue": "#79bce6", "teal": "#1f7f80", "cyan": "#22a7c4",
    "purple": "#6a3d9a", "violet": "#6a3d9a", "pink": "#ec8fb4", "magenta": "#c42a82",
    "brown": "#6b4226", "coffee brown": "#4d3224", "coffee": "#4d3224", "dark brown": "#452d20", "chocolate": "#4a2c1d", "walnut": "#5b3b27", "wood": "#a9794c", "oak": "#b88a57", "tan": "#c3a27a", "khaki": "#b5a27a",
    "bronze": "#8a6234", "copper": "#b0683a", "brass": "#b08d43", "transparent": "#dfe5e6", "clear": "#dfe5e6", "natural": "#e6dfd0",
}
_COLOR = re.compile(r"\b(" + "|".join(re.escape(c).replace(r"\ ", r"\s+") for c in sorted(COLORS, key=len, reverse=True)) + r")\b", re.I)
# Bundles whose name doesn't say which colours are in them, in the order of the shop's picture
BUNDLES = [(r"\bSUNLU\b.*\bPLA\b.*\b16 Color Bundle\b", [
    ("pink", "#f983b7"), ("olive green", "#56734b"), ("light brown", "#bc946f"), ("blue", "#4344ea"), ("green", "#00ce2e"), ("yellow", "#d5d22d"), ("orange", "#f78027"), ("red", "#f04050"),
    ("transparent blue", "#2e40be"), ("transparent orange", "#f76621"), ("transparent red", "#dd2629"), ("transparent clear", "#dfe5e6"), ("silver", "#a9aaaf"), ("grey", "#777777"), ("white", "#f4f4f1"), ("black", "#1b1b1b")])]
_BRANDS = ("eSUN", "SUNLU", "ELEGOO", "Polymaker", "AMOLEN", "Bambu Lab", "Overture", "Hatchbox", "Creality", "Inland", "Prusament", "Anycubic", "Jayo", "Kingroon", "Geeetech", "TTYT3D", "Eryone", "Ziro")


class HomeError(RuntimeError):
    pass


# ---- product names
def preset(name):
    """The Bambu Studio preset and the short material name."""
    n = name.lower()
    has = lambda *w: any(re.search(rf"\b{x}(?![\w])", n) for x in w)
    fiber = has("carbon fiber", "carbon fibre", r"\w+-cf", "cf")
    if has("petg"):
        return ("Generic PETG-CF", "PETG-CF") if fiber else ("Generic PETG HF", "fast PETG") if has("high speed", "rapid", "hf") else ("Generic PETG", "PETG")
    if has("tpu"):
        return "Generic TPU", "TPU"
    if has("asa"):
        return "Generic ASA", "ASA"
    if has("abs"):
        return "Generic ABS", "ABS"
    if has("nylon", r"pa\d*"):
        return "Generic PA", "nylon"
    if has("pla") or "pla+" in n:
        if fiber:
            return "Generic PLA-CF", "PLA-CF"
        if has("silk"):
            return "Generic PLA Silk", "silk PLA"
        if re.search(r"pla\+|pla plus", n):
            return ("eSUN PLA+" if "esun" in n else "Generic PLA"), "PLA+"
        return ("Generic PLA High Speed", "fast PLA") if has("high speed", "rapid") else ("Generic PLA", "PLA")
    return None, None


def spools(name, quantity=1):
    """The spools in one purchase: [{name, preset, color, left, unsure}]. `unsure` says what the product name leaves open."""
    kind, short = preset(name)
    if not kind:
        return []
    brand = next((b for b in _BRANDS if re.search(rf"\b{re.escape(b)}\b", name, re.I)), "")
    # colours joined with + are one spool each
    group = re.search(r"[A-Za-z][A-Za-z ]*(?:\+[A-Za-z][A-Za-z ]*)+", re.sub(r"\bPLA\+|\+/-", " ", name))
    colors = []
    if group:
        found = [_COLOR.findall(c) for c in group[0].split("+")]
        colors = [" ".join(f[-1].split()) for f in found] if all(found) else []
    pack = re.search(r"\b(\d+)\s*-?\s*(?:pack|pcs|spools|rolls)\b", name, re.I)
    count = max(len(colors), int(pack[1]) if pack and 1 <= int(pack[1]) <= 40 else 1)
    if not colors:
        c = [" ".join(c.split()) for c in _COLOR.findall(name)]
        mixed = re.search(r"\bmulti-?colou?r|\d+\s*(?:\w+\s)?(?:solid |transparent )?colou?rs?\b", name, re.I)
        colors = c[-1:] if count == 1 or (len({x.lower() for x in c}) == 1 and not mixed) else []
    # the weight of one spool: said to be per spool, or else the only one there is
    kg = [float(a) for a in re.findall(r"(\d+(?:\.\d+)?)\s*kg\b", name, re.I)]
    per = re.search(r"(\d+(?:\.\d+)?)\s*kg\s*(?:per|/|each)?\s*(?:\w+\s)?(?:spool|roll|each)", name, re.I)
    grams = 1000 * (float(per[1]) if per else kg[0] if kg else 1)
    if not per and count > 1 and re.search(r"kg\s*(?:in\s*)?total", name, re.I):
        grams /= count
    out = []
    known = next((c for pattern, c in BUNDLES if re.search(pattern, name, re.I) and len(c) == count), None)
    if known:
        return [{"name": f"{brand} {short} {c}", "preset": kind, "color": h, "left": round(grams), "unsure": []} for _ in range(quantity) for c, h in known]
    for _ in range(quantity):
        for i in range(count):
            c = colors[i] if i < len(colors) and len(colors) == count else colors[0] if len(colors) == 1 else None
            unsure = [w for w, x in (("colour", c is None), ("weight", not kg)) if x]
            label = " ".join(x for x in (brand, short, c.lower() if c else "") if x) + (f", {i + 1} of {count}" if c is None and count > 1 else "")
            out.append({"name": label, "preset": kind, "color": COLORS[c.lower()] if c else "#9a9a9a", "left": round(grams), "unsure": unsure})
    return out


# ---- smart-home
def base():
    return db.setting("home_url", URL)


def call(path, method="GET", body=None, scope=None):
    key = db.setting(KEYS[scope]) if scope else None
    if scope and not key:
        raise HomeError("Connect smart-home first, on 3D Studio's page")
    headers = {"Accept": "application/json", "Content-Type": "application/json"} | ({"Authorization": f"Bearer {key}"} if key else {})
    req = urllib.request.Request(base() + path, method=method, headers=headers, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            why = json.load(e).get("error")
        except (ValueError, AttributeError):
            why = None
        if e.code == 401:
            if scope:
                db.set_setting(KEYS[scope], "")           # so that the page offers to connect again
            raise HomeError("smart-home no longer accepts 3D Studio's key. Connect again.") from None
        raise HomeError(f"smart-home: {why or f'error {e.code}'}") from None
    except (OSError, ValueError) as e:
        raise HomeError(f"smart-home at {base()} didn't answer: {getattr(e, 'reason', e)}") from None


def connect_url(back, scope):
    """Where to send the browser to ask for access. The verifier stays here, and only its hash travels."""
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    db.set_setting("home_asked", json.dumps({"scope": scope, "state": state, "verifier": verifier, "at": time.time()}))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{base()}/apps/connect?" + urlencode({"name": "3D Studio", "scope": scope, "return": back, "state": state, "challenge": challenge})


def finish(state, code):
    """Trade the code for the key. Returns what it opens."""
    asked = json.loads(db.setting("home_asked") or "{}")
    db.set_setting("home_asked", "")
    if not asked or not secrets.compare_digest(asked["state"], state or "") or time.time() - asked["at"] > 900:
        raise HomeError("That connection was not started from here, or took too long. Try again.")
    if not code:
        raise HomeError("smart-home didn't give access.")
    db.set_setting(KEYS[asked["scope"]], call("/api/apps/token", "POST", {"code": code, "verifier": asked["verifier"]})["key"])
    return asked["scope"]


def disconnect(scope):
    if db.setting(KEYS[scope]):
        try:
            call("/api/apps/self", "DELETE", scope=scope)
        finally:
            db.set_setting(KEYS[scope], "")


def _lines(got):
    """(key, purchase, spool, spools in that purchase) for every spool in smart-home's list. The keys are the same for either kind of access."""
    seen = Counter()
    for p in got:
        pid = hashlib.sha256(f"{p['date']}|{p['name']}".encode()).hexdigest()[:16]
        l = spools(p["name"], p["quantity"]) or [{"name": p["name"][:60], "preset": "Generic PLA", "color": "#9a9a9a", "left": 1000, "unsure": ["type", "colour", "weight"]}]
        for s in l:
            yield f"{pid}-{seen[pid]}", p, s, len(l)
            seen[pid] += 1


def price_spools():
    """Fill in what the spools cost, where that isn't known yet. A pack's price is shared between its spools."""
    if not db.setting(KEYS["filament_prices"]):
        return
    want = {r["key"]: r["spool_id"] for r in db.rows("select b.key, b.spool_id from bought b join spools s on s.id = b.spool_id where s.price is null")}
    if not want:
        return
    for key, p, s, n in _lines(call("/api/apps/filament-prices", scope="filament_prices")["purchases"]):
        if key in want and p["price"] > 0:
            # by the weight it was sold with: some had been used before they were added here
            db.run("update spools set price=?, full_g=? where id=? and price is null", round(p["price"] / n, 2), s["left"], want[key])


def bought():
    """Every spool bought that isn't on the page yet, or said to be used up: newest first."""
    done = {r["key"] for r in db.rows("select key from bought")}
    return [s | {"key": key, "product": p["name"], "date": p["date"], "store": p["store"]}
            for key, p, s, _ in _lines(call("/api/apps/filament", scope="filament")["purchases"]) if key not in done]
