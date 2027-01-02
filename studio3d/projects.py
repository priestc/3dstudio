"""Installed projects: private clones of their repos, watched for new print revisions.

A project offers prints in 3d_prints/<name>/print.toml; see README.md."""
import hashlib
import json
import logging
import re
import shutil
import subprocess
import threading
import time
import tomllib
from pathlib import Path

import numpy as np

from . import db

FOLDER = "3d_prints"
FIRST_LAYER = 0.2                                # mm, in Bambu's 0.20 mm Standard
log = logging.getLogger(__name__)
lock = threading.Lock()


class ManifestError(ValueError):
    pass


def git(*args, cwd=None, timeout=300):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout, env={"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(Path.home())})
    if r.returncode:
        raise RuntimeError((r.stderr.strip() or f"git {args[0]} failed").splitlines()[-1])
    return r.stdout


def triangles(data):
    """Vertices of a binary or ASCII STL, n x 3 x 3."""
    n = int.from_bytes(data[80:84], "little") if len(data) >= 84 else -1
    if n > 0 and len(data) == 84 + 50 * n:
        return np.frombuffer(data, np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]), offset=84)["v"].reshape(-1, 3, 3)
    v = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
    if not v or len(v) % 3:
        raise ManifestError("not a valid STL file")
    return np.array(v, dtype=float).reshape(-1, 3, 3)


def shape_id(data):
    """The same shape gets the same id, whatever order or format its triangles were written in."""
    t = np.round(triangles(data).astype(float), 2) + 0.0
    t = np.round(t - t.reshape(-1, 3).min(0), 2) + 0.0
    # start each triangle at its lowest corner, then order the triangles
    p = t.reshape(-1, 3, 3)
    first = np.lexsort((p[:, :, 2], p[:, :, 1], p[:, :, 0]), axis=1)[:, 0]
    i = (first[:, None] + np.arange(3)) % 3
    p = p[np.arange(len(p))[:, None], i].reshape(-1, 9)
    p = p[np.lexsort(p.T[::-1])]
    return hashlib.sha256(p.astype("<f4").tobytes()).hexdigest()


def read_pauses(p, name, height, layer):
    """A part's pauses, each at the top of the first layer printed after it: what Bambu Studio's slider shows."""
    out = []
    for q in p["pauses"] if isinstance(p["pauses"], list) else [None]:
        at, note = (q.get("at"), str(q.get("note", "")).strip()) if isinstance(q, dict) else (None, "")
        if type(at) not in (int, float) or not note:
            raise ManifestError(f'{name}: each pause needs a height and what to do, such as {{ at = 7.2, note = "Drop the nut in" }}')
        n = round((at - FIRST_LAYER) / layer)
        if n < 1 or at > height + 0.01:
            raise ManifestError(f"{name}: can't pause at {at:g} mm, as the part is {height:g} mm tall")
        if abs(FIRST_LAYER + n * layer - at) > 0.01:
            below = FIRST_LAYER + int((at - FIRST_LAYER) / layer) * layer
            raise ManifestError(f"{name}: no layer ends at {at:g} mm. The nearest ones end at {below:g} and {below + layer:g} mm.")
        out.append({"at": round(at, 3), "note": note, "layer": n + 1})
    return sorted(out, key=lambda q: q["at"])


def read_manifest(path, repo):
    """print.toml -> dict, with every part's file read and stored. Raises ManifestError with a message for the page."""
    try:
        m = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ManifestError(f"print.toml: {e}") from None
    rev, parts = m.get("revision"), m.get("parts")
    if type(rev) is not int or rev < 1:
        raise ManifestError("print.toml needs a whole number: revision = 1")
    if not isinstance(parts, list) or not parts:
        raise ManifestError("print.toml needs at least one [[parts]]")
    out = {"title": str(m.get("title") or path.parent.name), "kind": str(m.get("kind", "test")), "notes": str(m.get("notes", "")).strip(),
           "material": str(m.get("material", "")).upper(), "settings": {}, "parts": []}
    for k, types in {"layer_height": (int, float), "walls": int, "infill": (int, float), "infill_pattern": str, "supports": bool, "brim": (int, float)}.items():
        if k in m.get("settings", {}):
            v = m["settings"][k]
            if not isinstance(v, types) or (isinstance(v, bool) and types is not bool):
                raise ManifestError(f"settings.{k} has the wrong type")
            out["settings"][k] = v
    if m.get("project"):
        out["project"] = str(m["project"]).strip()
    unknown = set(m.get("settings", {})) - set(out["settings"])
    if unknown:
        raise ManifestError(f"unknown settings: {', '.join(sorted(unknown))}")
    for p in parts:
        name = str(p.get("name") or Path(str(p.get("file", ""))).stem)
        f = (path.parent / str(p.get("file", ""))).resolve()
        if not f.is_relative_to(repo.resolve()):
            raise ManifestError(f"{name}: file is outside the repo")
        if not f.is_file():
            raise ManifestError(f"{name}: {p.get('file')} is not in the repo")
        data = f.read_bytes()
        try:
            sha = shape_id(data)
        except ManifestError as e:
            raise ManifestError(f"{name}: {e}") from None
        blob = db.BLOBS / f"{sha}.stl"
        if not blob.exists():
            tmp = blob.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(blob)
        if p.get("count", 1) != 1:
            raise ManifestError(f"{name}: a part is always one. Leave out count: how many to print is chosen on the page.")
        since = p.get("since", rev)
        if type(since) is not int or not 1 <= since <= rev:
            raise ManifestError(f"{name}: since must be a whole number, no higher than revision")
        out["parts"].append({"name": name, "file": f.name, "sha": sha, "since": since})
        if "pauses" in p:
            z = triangles(data)[:, :, 2]
            out["parts"][-1]["pauses"] = read_pauses(p, name, round(float(z.max() - z.min()), 2), out["settings"].get("layer_height", 0.2))
    names = [p["name"] for p in out["parts"]]
    if len(set(names)) != len(names):
        raise ManifestError("two parts have the same name")
    return rev, out


def read_project(path, repo):
    """project.toml -> dict: something made of several prints, those that name it as their project."""
    try:
        m = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ManifestError(f"project.toml: {e}") from None
    title = str(m.get("title", "")).strip()
    if not title:
        raise ManifestError("project.toml needs a title")
    out = {"slug": path.parent.name, "title": title, "notes": str(m.get("notes", "")).strip()}
    if m.get("design"):
        d = (path.parent / str(m["design"])).resolve()
        if not d.is_relative_to(repo.resolve()) or not d.is_dir():
            raise ManifestError(f"design: {m['design']} is not a folder in the repo")
        out["design"] = d.relative_to(repo.resolve()).as_posix()
    return out


def scan_projects(repo):
    """The projects described in a clone, and the problems found."""
    found, errors = [], []
    for path in sorted((repo / FOLDER).glob("*/project.toml")):
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(repo.resolve()):
                raise ManifestError("project.toml is a link out of the repo")
            p = read_project(path, repo)
            if p["title"] in [q["title"] for q in found]:
                raise ManifestError(f"there's already a project called {p['title']}")
            found.append(p)
        except ManifestError as e:
            errors.append(f"{path.parent.name}: {e}")
    return found, errors


def needed(rev):
    """Marks which parts of a revision still need printing: those whose shape hasn't come out of the printer yet."""
    m = json.loads(rev["manifest"])
    have = {r["sha"] for r in db.rows("select sha from have where project_id=? and slug=?", rev["project_id"], rev["slug"])}
    first = db.row("select min(revision) as n from revisions where project_id=? and slug=?", rev["project_id"], rev["slug"])["n"]
    for p in m["parts"]:
        # `since` covers what was printed before this app knew the project
        p["needed"] = p["sha"] not in have and p["since"] >= first
    return m


def scan(project):
    """Look through a clone for prints, and record revisions not seen before. Returns the problems found."""
    repo = db.REPOS / str(project["id"])
    about, errors = scan_projects(repo)
    db.run("update projects set about=? where id=?", json.dumps(about), project["id"])
    for path in sorted((repo / FOLDER).glob("*/print.toml")):
        slug = path.parent.name
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(repo.resolve()):
                raise ManifestError("print.toml is a link out of the repo")
            rev, m = read_manifest(path, repo)
        except ManifestError as e:
            errors.append(f"{slug}: {e}")
            continue
        text = json.dumps(m)
        latest = "select * from revisions where project_id=? and slug=? order by revision desc limit 1"
        old = db.row(latest, project["id"], slug)
        if old and rev < old["revision"] and not db.row("""select 1 from jobs j join revisions r on r.id = j.revision_id
                                                           where r.project_id=? and r.slug=? and r.revision>? and j.state!='sliced'""", project["id"], slug, rev):
            # numbers that were never sent to the printer can be used again; a plan nobody printed goes with them
            for j in db.rows("select j.id from jobs j join revisions r on r.id = j.revision_id where r.project_id=? and r.slug=? and r.revision>=? and j.state='sliced'",
                             project["id"], slug, rev):
                (db.JOBS / f"{j['id']}.gcode.3mf").unlink(missing_ok=True)
                db.run("delete from jobs where id=?", j["id"])
            db.run("delete from revisions where project_id=? and slug=? and revision>=? and id not in (select revision_id from jobs where revision_id is not null)",
                   project["id"], slug, rev)
            db.run("update revisions set state='new' where project_id=? and slug=? and revision=? and state='replaced'", project["id"], slug, rev)
            old = db.row(latest, project["id"], slug)
        if old is None or rev > old["revision"]:
            db.run("update revisions set state='replaced' where project_id=? and slug=? and state='new'", project["id"], slug)
            db.run("insert into revisions(project_id, slug, revision, manifest, commit_id, found) values(?,?,?,?,?,?)", project["id"], slug, rev, text, project["head"], time.time())
        elif rev == old["revision"] and old["manifest"] != text:
            if [(p["name"], p["sha"]) for p in json.loads(old["manifest"])["parts"]] != [(p["name"], p["sha"]) for p in m["parts"]] and old["state"] != "new":
                errors.append(f"{slug}: its parts changed, but it's still revision {rev}. Raise the number to offer it again.")
            else:                                # notes, settings or pauses: also for when it's offered again
                db.run("update revisions set manifest=?, commit_id=? where id=?", text, project["head"], old["id"])
        elif rev < old["revision"]:
            errors.append(f"{slug}: revision went back from {old['revision']} to {rev}, but a later one than {rev} was already sent to the printer")
    return errors


def check(project_id):
    """Fetch a project if its repo has moved on, and scan it."""
    with lock:
        p = db.row("select * from projects where id=?", project_id)
        if not p:
            return
        repo = db.REPOS / str(p["id"])
        try:
            head = git("ls-remote", "--", p["url"], "HEAD", timeout=60).split()
            if not head:
                raise RuntimeError("the repo is empty")
            head = head[0]
            if head != p["head"] or not repo.exists():
                if not (repo / ".git").exists():
                    shutil.rmtree(repo, ignore_errors=True)
                    git("clone", "-q", "--depth", "1", "--", p["url"], str(repo), timeout=900)
                else:
                    git("fetch", "-q", "--depth", "1", "origin", "HEAD", cwd=repo, timeout=900)
                    git("reset", "-q", "--hard", "FETCH_HEAD", cwd=repo)
                p["head"] = git("rev-parse", "HEAD", cwd=repo).strip()
                errors = scan(p)
                db.run("update projects set head=?, checked=?, error=? where id=?", p["head"], time.time(), "\n".join(errors) or None, p["id"])
            else:
                db.run("update projects set checked=? where id=?", time.time(), p["id"])
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            log.warning("%s: %s", p["name"], e)
            db.run("update projects set head=null, checked=?, error=? where id=?", time.time(), f"Couldn't read {p['url']}: {e}", p["id"])


def install(url):
    url = url.strip().removesuffix("/")
    if re.fullmatch(r"[\w.-]+/[\w.-]+", url):
        url = "https://github.com/" + url
    if not re.fullmatch(r"https://[\w.-]+/[\w./-]+", url) and not (url.startswith("file:///") and db.setting("allow_local")):
        raise ValueError("Give a GitHub repo, such as priestc/takeloom, or its https:// address")
    if not url.endswith(".git") and url.startswith("https://github.com/"):
        url += ".git"
    name = url.removesuffix(".git").rsplit("/", 1)[-1]
    if db.row("select id from projects where url=? or name=?", url, name):
        raise ValueError(f"{name} is already installed")
    pid = db.run("insert into projects(name, url) values(?,?)", name, url)
    check(pid)
    p = db.row("select * from projects where id=?", pid)
    if not p["head"]:
        db.run("delete from projects where id=?", pid)
        raise ValueError(p["error"])
    return pid


def remove(pid):
    with lock:
        db.run("delete from projects where id=?", pid)
        shutil.rmtree(db.REPOS / str(int(pid)), ignore_errors=True)


def watch(every=60):
    while True:
        for p in db.rows("select id from projects"):
            try:
                check(p["id"])
            except Exception:
                log.exception("checking project %s", p["id"])
        time.sleep(every)
