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

from . import db

MACHINE, PROCESS, MODEL = "Bambu Lab H2D 0.4 nozzle", "0.20mm Standard @BBL H2D", "O1D"
PLATE = "Textured PEI Plate"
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


def _add_pauses(src, dest, pauses):
    """The command line has no option for pauses, but obeys the ones saved in a project."""
    at = {}
    for z, note in pauses:
        if note not in at.setdefault(z, []):
            at[z].append(note)
    layers = "".join(f'<layer top_z="{z:g}" type="1" extruder="1" color="" extra={quoteattr("; ".join(n))} gcode="M400 U1"/>\n' for z, n in sorted(at.items()))
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as o:
        for i in z.infolist():
            data = z.read(i)
            if i.filename == "Metadata/project_settings.config":          # left empty by the command line, which then can't find a nozzle
                data = json.dumps(json.loads(data) | {"extruder_nozzle_stats": ["Standard#1"] * 2, "extruder_nozzle_stats_new": ["Standard#1"] * 2})
            o.writestr(i.filename, data)
        o.writestr("Metadata/custom_gcode_per_layer.xml", f'<?xml version="1.0" encoding="utf-8"?>\n<custom_gcodes_per_layer>\n<plate>\n<plate_info id="1"/>\n{layers}'
                   '<mode value="SingleExtruder"/>\n</plate>\n</custom_gcodes_per_layer>\n')
    return len(at)


def slice_parts(parts, settings, preset, color, nozzle, dest, pauses=()):
    """Slice [(path, name, count)] on one plate into `dest`, a print-ready .gcode.3mf. nozzle: 1 left, 2 right.
    pauses: [(height, what to do)], each before the layer that ends at that height.
    Returns {"grams", "seconds"}."""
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

        out, stops = tmp / "out.gcode.3mf", 0
        if pauses:                               # arrange them in a project, add the pauses, then slice that
            bambu("plain.3mf", "--arrange", "1", *files)
            stops = _add_pauses(tmp / "plain.3mf", tmp / "project.3mf", pauses)
            res = bambu(out.name, "--slice", "0", str(tmp / "project.3mf"))
        else:
            res = bambu(out.name, "--arrange", "1", "--slice", "0", *files)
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
        meta["printer_model_id"].set("value", MODEL)
        tmp = dest.with_suffix(".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as o:
            for i in z.infolist():
                o.writestr(i.filename, ET.tostring(info, xml_declaration=True, encoding="UTF-8") if i.filename == "Metadata/slice_info.config" else z.read(i))
    tmp.replace(dest)
    return {"grams": round(grams, 2), "seconds": round(seconds)}
