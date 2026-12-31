"""Slicing with Bambu Studio's own command line and profiles, so results match the desktop app."""
import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import quoteattr
from pathlib import Path

import numpy as np

from . import db

MACHINE, PROCESS, MODEL = "Bambu Lab H2D 0.4 nozzle", "0.20mm Standard @BBL H2D", "O1D"
PLATE = "Textured PEI Plate"
AREA = (50, 40, 300, 280)                        # mm: where prints may be moved to. Both nozzles reach it, and it's off the cooler edges
WARPS = re.compile(r"\b(ABS|ASA|PA)\b")          # these stay in the middle, where the heat is most even
PRESETS = ["Generic PETG", "Generic PETG HF", "Generic PLA", "Generic PLA High Speed", "Generic PLA Silk", "Generic PLA-CF", "Generic PETG-CF", "Generic TPU", "Generic TPU for AMS", "Generic ASA", "Generic ABS", "Generic PA", "eSUN PLA+",
           "Bambu PLA Basic", "Bambu PLA Matte", "Bambu PLA Wood", "Bambu PETG Basic", "Bambu PETG HF", "Bambu TPU 95A HF"]


class SliceError(RuntimeError):
    pass


def install():
    """(command, profile folder) of Bambu Studio, unpacked from its AppImage on Linux."""
    app = Path(os.environ.get("STUDIO3D_BAMBU", db.HOME / "bambu-studio"))
    for exe, prof in ((app / "AppRun", app / "resources/profiles/BBL"),
                      (Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio"), Path("/Applications/BambuStudio.app/Contents/Resources/profiles/BBL"))):
        if exe.exists() and prof.exists():
            return exe, prof
    raise SliceError(f"Bambu Studio isn't installed here (looked in {app})")


@functools.lru_cache(None)
def _index(folder):
    return {(k, f.stem): f for k in ("machine", "process", "filament") for f in (Path(folder) / k).rglob("*.json")}


def profile(folder, kind, name):
    """A preset with everything it inherits, which the command line doesn't look up by itself."""
    ix = _index(folder)
    if (kind, name) not in ix:
        raise SliceError(f"Bambu Studio has no {kind} preset called {name}")
    d = json.loads(ix[kind, name].read_text())
    parent = d.pop("inherits", None)
    out = profile(folder, kind, parent) if parent else {}
    for i in d.pop("include", None) or []:
        if (kind, i) in ix:
            out.update(profile(folder, kind, i))
    return out | d


def presets():
    try:
        ix = _index(install()[1])
    except SliceError:
        return PRESETS
    return [p for p in PRESETS if ("filament", f"{p} @BBL H2D") in ix]


def process_settings(s):
    out = {"curr_bed_type": PLATE, "enable_support": "1" if s.get("supports") else "0"}
    for k, key, f in (("walls", "wall_loops", str), ("infill", "sparse_infill_density", lambda v: f"{v:g}%"), ("infill_pattern", "sparse_infill_pattern", str), ("layer_height", "layer_height", str)):
        if k in s:
            out[key] = f(s[k])
    if "brim" in s:
        out |= {"brim_type": "outer_only" if s["brim"] else "no_brim", "brim_width": str(s["brim"])}
    return out


def _footprint(z):
    """(x0, y0, x1, y1) on the plate of everything in a project."""
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    path = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"
    turned = lambda v, t: v @ t[:3] + t[3]
    matrix = lambda e: np.array((e.get("transform") or "1 0 0 0 1 0 0 0 1 0 0 0").split(), float).reshape(4, 3)
    model = ET.fromstring(z.read("3D/3dmodel.model"))
    objects, at = {o.get("id"): o for o in model.findall("m:resources/m:object", ns)}, []
    for item in model.findall("m:build/m:item", ns):
        for c in objects[item.get("objectid")].findall("m:components/m:component", ns):
            mesh = next(o for o in ET.fromstring(z.read(c.get(path).lstrip("/"))).iter(f"{{{ns['m']}}}object") if o.get("id") == c.get("objectid"))
            v = np.array([[p.get(k) for k in "xyz"] for p in mesh.iter(f"{{{ns['m']}}}vertex")], float)
            at.append(turned(turned(v, matrix(c)), matrix(item))[:, :2])
    at = np.concatenate(at)
    return [*at.min(0), *at.max(0)]


def choose_spot(box, used):
    """How far to move a print so that it lands where the fewest earlier ones were: (dx, dy). The nearest to where it is wins a tie."""
    w, h = box[2] - box[0], box[3] - box[1]
    steps = lambda lo, hi, now, size: [now] if size >= hi - lo else sorted({*np.arange(lo, hi - size, 10), hi - size, min(max(now, lo), hi - size)})
    best = None
    for x in steps(AREA[0], AREA[2], box[0], w):
        for y in steps(AREA[1], AREA[3], box[1], h):
            worn = sum(max(0, min(x + w, u[2]) - max(x, u[0])) * max(0, min(y + h, u[3]) - max(y, u[1])) for u in used)
            rank = (round(worn), (x - box[0]) ** 2 + (y - box[1]) ** 2)
            if best is None or rank < best[0]:
                best = rank, (float(x - box[0]), float(y - box[1]))
    return best[1]


def _edit_project(src, dest, pauses, used):
    """What the command line has no options for, but obeys when it's saved in a project: where the parts go, and the pauses."""
    at, new = {}, {}
    for z, note in pauses:
        if note not in at.setdefault(z, []):
            at[z].append(note)
    layers = "".join(f'<layer top_z="{z:g}" type="1" extruder="1" color="" extra={quoteattr("; ".join(n))} gcode="M400 U1"/>\n' for z, n in sorted(at.items()))
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as o:
        if used is not None and z.read("Metadata/model_settings.config").count(b"<plate>") == 1:
            dx, dy = choose_spot(_footprint(z), used)

            def move(m):
                t = m[2].split()
                return f"{m[1]}{' '.join([*t[:9], f'{float(t[9]) + dx:.5f}', f'{float(t[10]) + dy:.5f}', t[11]])}{m[3]}"
            text, n = re.subn(r'(<item [^>]*transform=")([^"]+)(")', move, z.read("3D/3dmodel.model").decode())
            if not n:
                raise SliceError("Bambu Studio's project looks different now, so 3D Studio can't place the parts")
            new["3D/3dmodel.model"] = text
        for i in z.infolist():
            data = new.get(i.filename) or z.read(i)
            if i.filename == "Metadata/project_settings.config":          # left empty by the command line, which then can't find a nozzle
                data = json.dumps(json.loads(data) | {"extruder_nozzle_stats": ["Standard#1"] * 2, "extruder_nozzle_stats_new": ["Standard#1"] * 2})
            o.writestr(i.filename, data)
        if at:
            o.writestr("Metadata/custom_gcode_per_layer.xml", f'<?xml version="1.0" encoding="utf-8"?>\n<custom_gcodes_per_layer>\n<plate>\n<plate_info id="1"/>\n{layers}'
                       '<mode value="SingleExtruder"/>\n</plate>\n</custom_gcodes_per_layer>\n')
    return len(at)


def slice_parts(parts, settings, preset, color, nozzle, dest, pauses=(), used=()):
    """Slice [(path, name, count)] on one plate into `dest`, a print-ready .gcode.3mf. nozzle: 1 left, 2 right.
    pauses: [(height, what to do)], each before the layer that ends at that height.
    used: where on the plate earlier prints were, as (x0, y0, x1, y1) in mm, to go easy on those spots.
    Returns {"grams", "seconds", "spot"}."""
    exe, folder = install()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name, d in (("machine", profile(folder, "machine", MACHINE)),
                        ("process", profile(folder, "process", PROCESS) | process_settings(settings)),
                        ("filament", profile(folder, "filament", f"{preset} @BBL H2D") | {"filament_colour": [color]})):
            (tmp / f"{name}.json").write_text(json.dumps(d | {"from": "system"}))
        files = []
        for i, (path, label, count) in enumerate(parts):          # the copies are named, so the printer's screen can skip a failed one
            for k in range(count):
                f = tmp / f"{re.sub(r'[^A-Za-z0-9]+', '_', label)}{f'_{k + 1}' if count > 1 else ''}_{i}.stl"
                shutil.copyfile(path, f)
                files.append(str(f))
        base = [str(exe), "--curr-bed-type", PLATE, "--load-settings", f"{tmp}/machine.json;{tmp}/process.json", "--load-filaments", f"{tmp}/filament.json",
               "--filament-map-mode", "Manual", "--filament-map", str(nozzle), "--outputdir", str(tmp)]
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}

        def bambu(out, *args):
            (tmp / "result.json").unlink(missing_ok=True)
            try:
                r = subprocess.run([*base, "--export-3mf", out, *args], cwd=tmp, capture_output=True, text=True, errors="replace", timeout=900, env=env)
            except subprocess.TimeoutExpired:
                raise SliceError("Slicing took more than 15 minutes, so it was stopped") from None
            res = json.loads((tmp / "result.json").read_text()) if (tmp / "result.json").exists() else {}
            if r.returncode or res.get("return_code", 0 if "--slice" not in args else 1) or not (tmp / out).exists():
                raise SliceError("Bambu Studio couldn't slice this: " + (res.get("error_string") or "\n".join((r.stderr or r.stdout).strip().splitlines()[-3:]) or f"exit code {r.returncode}"))
            return res

        out = tmp / "out.gcode.3mf"              # arrange the parts in a project, edit that, then slice it
        bambu("plain.3mf", "--arrange", "1", *files)
        stops = _edit_project(tmp / "plain.3mf", tmp / "project.3mf", pauses, None if WARPS.search(preset) else used)
        res = bambu(out.name, "--slice", "0", str(tmp / "project.3mf"))
        if len(res.get("sliced_plates", [])) != 1:
            raise SliceError(f"These parts need {len(res.get('sliced_plates', []))} plates. Choose fewer, and print the rest after.")
        return _finish(out, Path(dest), nozzle, stops)


def _finish(src, dest, nozzle, stops=0):
    """Read the totals, and fill in the printer model, which the command line leaves empty."""
    with zipfile.ZipFile(src) as z:
        info = ET.fromstring(z.read("Metadata/slice_info.config"))
        plate = info.find("plate")
        meta = {m.get("key"): m for m in plate.findall("metadata")}
        if meta["filament_maps"].get("value") != str(nozzle):
            raise SliceError("Bambu Studio picked the other nozzle than the one this spool feeds")
        grams = sum(float(f.get("used_g")) for f in plate.findall("filament"))
        seconds = float(meta["prediction"].get("value"))
        if not grams:
            raise SliceError("Bambu Studio made a file that uses no filament")
        got = z.read("Metadata/plate_1.gcode").count(b"\n; PAUSE_PRINTING\nM400 U1")
        if got != stops:
            raise SliceError(f"Bambu Studio put {got} pauses in this print instead of {stops}")
        spot = [round(v, 1) for v in json.loads(z.read("Metadata/plate_1.json"))["bbox_all"]]
        meta["printer_model_id"].set("value", MODEL)
        tmp = dest.with_suffix(".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as o:
            for i in z.infolist():
                o.writestr(i.filename, ET.tostring(info, xml_declaration=True, encoding="UTF-8") if i.filename == "Metadata/slice_info.config" else z.read(i))
    tmp.replace(dest)
    return {"grams": round(grams, 2), "seconds": round(seconds), "spot": spot}
