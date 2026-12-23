"""로컬 하네스 DB에서 현재 프로젝트의 작업, 에이전트, MCP 기록을 읽는다."""
from contextlib import contextmanager, closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import time

import profiles


def database_path():
    return Path(os.environ.get("HARNESS_HOME") or Path.home() / ".local/state/ai-dev-kit").expanduser().absolute() / "harness.sqlite"


@contextmanager
def open_database():
    path = database_path()
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        yield db


def timestamp(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S") if ms else ""


class History:
    def __init__(self, db, root):
        self.db = db
        self.tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} if db else set()
        record = profiles.current()
        self.params = {}
        if record and "projects" in self.tables:
            scope = (record["profile_id"], record["project_id"])
            owners = {
                Path(repo["path"]): (project["profile_id"], project["project_id"])
                for profile in profiles.profiles()
                for project in profiles.projects(profile["profile_id"])
                for repo in project["repositories"].values()
            }
            common_dirs = {repo["common_dir"] for repo in record["repositories"].values()}
            for row in db.execute("SELECT id,path FROM projects"):
                path = Path(row[1]).resolve()
                try:
                    _, common = profiles.repository(path)
                except (ValueError, OSError):
                    # Historical paths can no longer exist. Use the most specific registered boundary.
                    ancestor = next((p for p in (path, *path.parents) if p in owners), None)
                    belongs = owners.get(ancestor) == scope
                else:
                    belongs = str(common) in common_dirs
                if belongs:
                    self.params[f"id{len(self.params)}"] = row[0]
            self.scope = "id IN (" + ",".join(":" + key for key in self.params) + ")" if self.params else "0"
        else:
            location = str(root)
            self.params = {"root": location, "prefix": location.rstrip("/") + "/"}
            self.scope = "(path=:root OR substr(path,1,length(:prefix))=:prefix)"

    def select(self, required, query, **values):
        if not {"projects", *required} <= self.tables:
            return []
        scope = "WITH scoped AS (SELECT id,path FROM projects WHERE " + self.scope + ") "
        return self.db.execute(scope + query, {**self.params, **values}).fetchall()

    def tasks(self, key=None):
        if not {"projects", "tasks"} <= self.tables:
            return []
        source = "t.source" if "source" in {r[1] for r in self.db.execute("PRAGMA table_info(tasks)")} else "NULL"
        repo = "p.repo" if "repo" in {r[1] for r in self.db.execute("PRAGMA table_info(projects)")} else "NULL"
        return self.select(["tasks"], f"""SELECT t.id,t.title,t.engine,t.stage,t.status,t.updated,p.path,
            {source} AS source,{repo} AS repo FROM tasks t JOIN scoped s ON s.id=t.project
            JOIN projects p ON p.id=s.id WHERE (:key IS NULL OR t.id=:key)
            ORDER BY t.updated DESC,t.id""", key=key)

    def agents(self, needle, offset, limit, key=None):
        return self.select(["tasks", "agent_runs"], """SELECT a.id,a.task,a.role,a.engine,a.state,a.started,
            a.ended,a.objective,t.title FROM agent_runs a JOIN tasks t ON t.id=a.task JOIN scoped p ON p.id=t.project
            WHERE (:key IS NULL OR t.id=:key)
            AND instr(lower(t.title||' '||t.id||' '||a.role||' '||a.engine||' '||a.objective),lower(:q))>0
            ORDER BY a.started DESC,a.id DESC LIMIT :n OFFSET :i""", key=key, q=needle, i=offset, n=limit)

    def events(self, key, offset, limit):
        return self.select(["tasks", "events"], """SELECT e.at,e.kind,e.detail FROM events e
            JOIN tasks t ON t.id=e.task JOIN scoped p ON p.id=t.project WHERE t.id=:key
            ORDER BY e.id DESC LIMIT :n OFFSET :i""", key=key, i=offset, n=limit)

    def clients(self):
        return self.select(["mcp_clients"], """SELECT p.path,c.client,max(c.seen) seen,max(c.last_call) last_call,
            max(c.ended IS NULL AND c.seen>:cutoff) connected FROM mcp_clients c JOIN scoped p ON p.id=c.project
            GROUP BY p.id,c.client ORDER BY connected DESC,seen DESC""", cutoff=int(time.time() * 1000) - 45000)

    def servers(self, offset, limit):
        return self.select(["agent_mcp", "tasks"], """SELECT m.server,m.engine,m.status,m.tool,m.observed,t.id,t.title
            FROM agent_mcp m JOIN tasks t ON t.id=m.task JOIN scoped p ON p.id=t.project
            ORDER BY m.observed DESC,m.task,m.engine,m.server LIMIT :n OFFSET :i""", i=offset, n=limit)
