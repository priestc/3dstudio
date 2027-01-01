import argparse
import logging
import threading

from . import db, projects


def main():
    ap = argparse.ArgumentParser(prog="3dstudio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the web page and watch the installed projects")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=5075)
    c = sub.add_parser("check", help="check a repo's 3d_prints folder before committing it")
    c.add_argument("repo", nargs="?", default=".")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if a.cmd == "check":
        raise SystemExit(check(a.repo))
    from waitress import serve

    from .web import app, printer
    db.init()
    printer.start()
    threading.Thread(target=projects.watch, daemon=True).start()
    print(f"3D Studio on http://{a.host}:{a.port}", flush=True)
    serve(app, host=a.host, port=a.port, threads=12)


def check(repo):
    import tempfile
    from pathlib import Path
    repo, bad = Path(repo).resolve(), 0
    found = sorted((repo / projects.FOLDER).glob("*/print.toml"))
    if not found:
        print(f"no {projects.FOLDER}/*/print.toml in {repo}")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        db.BLOBS = Path(tmp)
        for f in found:
            try:
                rev, m = projects.read_manifest(f, repo)
                print(f"ok    {f.parent.name}: revision {rev}, changed in it: {', '.join(p['name'] for p in m['parts'] if p['since'] == rev) or 'nothing'}")
            except projects.ManifestError as e:
                bad = 1
                print(f"FAIL  {f.parent.name}: {e}")
    about, errors = projects.scan_projects(repo)
    for a in about:
        print(f"ok    {a['slug']}: project {a['title']}")
    for e in errors:
        bad = 1
        print(f"FAIL  {e}")
    return bad
