"""SQLite storage. One connection per call: simple, and safe from any thread."""
import contextlib
import json
import os
import sqlite3
import time
from pathlib import Path

HOME = Path(os.environ.get("STUDIO3D_HOME", Path.home() / ".local/share/3dstudio"))
BLOBS, REPOS, JOBS = HOME / "parts", HOME / "repos", HOME / "jobs"

SCHEMA = """
create table if not exists projects(id integer primary key, name text unique, url text unique, head text, checked real, error text);
create table if not exists revisions(id integer primary key, project_id integer references projects(id) on delete cascade, slug text,
  revision integer, manifest text, commit_id text, found real, state text default 'new', unique(project_id, slug, revision));
create table if not exists spools(id integer primary key, name text, material text, preset text, color text, net_g real, slot text, archived integer default 0, added real);
create table if not exists jobs(id integer primary key, revision_id integer, title text, parts text, spool_id integer, slot text, nozzle integer, est_g real, est_s real,
  state text, progress real default 0, message text, created real, started real, ended real, used_g real, subtask text);
create table if not exists usage(id integer primary key, spool_id integer, job_id integer unique, grams real, note text, at real);
create table if not exists have(project_id integer, slug text, sha text, primary key(project_id, slug, sha));
create table if not exists bought(key text primary key, spool_id integer);
create table if not exists stock(product_id integer primary key, count integer, bought integer, note text, hidden integer);
create table if not exists objects(id integer primary key, name text, count integer, counted integer, note text, hidden integer);
create table if not exists done(project_id integer references projects(id) on delete cascade, slug text, revision integer, at real, primary key(project_id, slug));
create table if not exists settings(key text primary key, value text);
"""


@contextlib.contextmanager
def connect():
    c = sqlite3.connect(HOME / "studio.db", timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("pragma foreign_keys=on")
    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    for d in (HOME, BLOBS, REPOS, JOBS):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(HOME, 0o700)                    # the printer's access code is in here
    with connect() as c:
        c.execute("pragma journal_mode=wal")
        c.executescript(SCHEMA)
        have = {r["name"] for r in c.execute("pragma table_info(spools)")}
        for col in ("price", "full_g"):          # what a full spool cost, and how much was on it
            if col not in have:
                c.execute(f"alter table spools add column {col} real")
        if "spot" not in {r["name"] for r in c.execute("pragma table_info(jobs)")}:       # where on the plate it was: [x0, y0, x1, y1]
            c.execute("alter table jobs add column spot text")
        if "about" not in {r["name"] for r in c.execute("pragma table_info(projects)")}:      # what its project.toml files say
            c.execute("alter table projects add column about text")
            c.execute("update projects set head=null")                                        # read them all again
        # work that a restart cut short
        cut = [r["id"] for r in c.execute("select id from jobs where state='sending'")]
        c.execute("delete from jobs where state='slicing'")
    for i in cut:
        drop_job(i, "3D Studio restarted while sending this print. Look at the printer before trying again.")


def rows(sql, *a):
    with connect() as c:
        return [dict(r) for r in c.execute(sql, a)]


def row(sql, *a):
    r = rows(sql, *a)
    return r[0] if r else None


def run(sql, *a):
    with connect() as c:
        return c.execute(sql, a).lastrowid


def setting(key, default=None):
    r = row("select value from settings where key=?", key)
    return r["value"] if r else default


def set_setting(key, value):
    run("insert into settings values(?,?) on conflict(key) do update set value=excluded.value", key, value)


def spools():
    return rows("""select s.*, round(s.net_g - coalesce((select sum(grams) from usage u where u.spool_id = s.id), 0), 1) as left_g
                   from spools s where not archived order by slot is null, slot, name""")


def offer_again(c, rid):
    """A print of this revision failed: offer it again, unless a newer one has taken its place."""
    c.execute("""update revisions set state = case when exists(select 1 from revisions n where n.project_id = revisions.project_id and n.slug = revisions.slug
                 and n.revision > revisions.revision) then 'replaced' else 'new' end where id=? and state='printing'""", (rid,))


def drop_job(job_id, message):
    """A print that never started: it used nothing."""
    with connect() as c:
        if c.execute("update jobs set state='failed', message=?, ended=?, used_g=0 where id=? and state='sending'", (message, time.time(), job_id)).rowcount:
            offer_again(c, c.execute("select revision_id from jobs where id=?", (job_id,)).fetchone()[0])


def finish_job(job_id, state, message=None, fraction=1.0):
    """Close a job and take its filament off the spool. Runs once per job, however often the printer reports the end."""
    with connect() as c:
        j = c.execute("select * from jobs where id=?", (job_id,)).fetchone()
        if not j or j["state"] in ("finished", "failed"):
            return
        used = None if j["est_g"] is None else round(j["est_g"] * max(0.0, min(1.0, fraction)), 2)
        now = time.time()
        c.execute("update jobs set state=?, message=?, ended=?, used_g=?, progress=? where id=?", (state, message, now, used, round(100 * fraction), job_id))
        if used and j["spool_id"]:
            c.execute("insert or ignore into usage(spool_id, job_id, grams, note, at) values(?,?,?,?,?)", (j["spool_id"], job_id, used, j["title"], now))
        if state == "failed":
            offer_again(c, j["revision_id"])
        if state == "finished" and j["revision_id"]:
            r = c.execute("select * from revisions where id=?", (j["revision_id"],)).fetchone()
            if r:
                c.executemany("insert or ignore into have values(?,?,?)", [(r["project_id"], r["slug"], p["sha"]) for p in json.loads(j["parts"])])
                c.execute("update revisions set state='printed' where id=?", (r["id"],))
