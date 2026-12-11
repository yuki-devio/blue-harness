import json
import os
import sqlite3
import time
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

CLI = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts/blue.py"


class DashboardTest(unittest.TestCase):
    def test_workspace_list_dispatch_tree_download_and_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            subprocess.run([sys.executable, str(CLI), "init", "--scan-only", "."], cwd=root,
                           stdout=subprocess.DEVNULL, check=True)
            server = subprocess.Popen([sys.executable, str(CLI), "dashboard", "--workspace", str(root), "--port", "0"],
                                      cwd=root, stdout=subprocess.PIPE, text=True)
            try:
                url = server.stdout.readline().split(" · ")[1]
                def get(path):
                    with urlopen(url + path, timeout=3) as response:
                        return response.read().decode()
                self.assertIn("진행 중인 실행이 없습니다", get(""))
                self.assertIn("아직 실행 기록", get("history"))
                self.assertFalse((root / ".blue-harness/runtime").exists())

                def workflow(*args):
                    return subprocess.check_output([sys.executable, str(CLI), "workflow", *args], cwd=root, text=True)

                run_id = "orca:run/1"
                request = ("GitHub #3 구현. 선행 #2 로컬 커밋 기준. docs/api.md 문서 기준. "
                           "스튜디오에서 작품 등록과 편집을 구현한다. "
                           "기존 인증 조건을 검증하고 모바일 회차 검토 흐름을 보존한다.\n"
                           "후속검색키 <테스트> <!-- blue-harness:trace -->")
                workflow("orca-run", "run/1", "--event", "started", "--task", request)
                common = ["--run-id", "run/1", "--runtime", "codex"]
                workflow("announce", "auto", "--step", "route", "--dispatch", "router-1", "--event", "started", *common)
                workflow("announce", "implementation", "--step", "implement", "--dispatch", "dev-1",
                         "--event", "started", "--parent-dispatch", "router-1", "--policy-decision", "14일 허용",
                         "--issue-url", "https://github.com/demo/app/issues/82", *common)
                query = "?" + urlencode({"id": run_id})
                index = get("history")
                self.assertIn('href="/run' + query + '"', index)
                title = "GitHub #3 구현 · 스튜디오에서 작품 등록과 편집을 구현한다."
                self.assertIn(title, index)
                self.assertNotIn("후속검색키", index)
                self.assertIn(title, get("history?" + urlencode({"q": "후속검색키"})))
                detail = get("run" + query)
                self.assertIn("<h1>" + title + "</h1>", detail)
                self.assertIn("작업 요청 원문", detail)
                self.assertIn("후속검색키 &lt;테스트&gt;", detail)
                self.assertIn("Orca 오케스트레이터", detail)
                self.assertIn("정책 인계 수신 · 14일 허용", detail)
                self.assertIn("demo/app#82", detail)
                self.assertNotIn("<테스트>", detail)
                workflow("announce", "implementation", "--step", "implement", "--dispatch", "dev-1",
                         "--event", "waiting", "--message", "정책 결정 필요", *common)
                view = get("active?live=0")
                self.assertIn("정책 결정 필요", view)
                self.assertIn("업무 분류", view)
                self.assertIn("map-tree", view)
                self.assertNotIn('http-equiv="refresh"', view)
                self.assertIn('http-equiv="refresh"', get(""))
                self.assertNotIn("map-tree", index)
                self.assertIn('class="metric amber"', view)
                document = Path(workflow("journal", run_id, "--save").strip())
                markdown = get("journal" + query)
                self.assertEqual(markdown, document.read_text())
                self.assertIn("    - **업무 분류 에이전트**", markdown)
                self.assertIn("        - **개발 에이전트**", markdown)
                workflow("orca-run", "run/1", "--event", "completed", "--task", "환불 <테스트>")
                self.assertIn('status completed', get("history"))
                archive = document.parent / "old.md"
                archive.write_text("# 예전 문서\n<script>bad()</script>")
                self.assertIn("old.md", get("history"))
                self.assertIn("&lt;script&gt;", get("archive?id=old.md"))
                for path in ["run?id=unknown", "archive?id=..%2Fold.md", "archive?id=..%2Fworkflows.sqlite3"]:
                    with self.assertRaises(HTTPError) as error:
                        get(path)
                    self.assertEqual(error.exception.code, 404)
            finally:
                server.terminate()
                server.wait(timeout=5)
                server.stdout.close()

    def test_local_harness_scope_mcp_liveness_and_worker_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            root = base / "suite_percent%"
            root.mkdir()
            # Similar literal prefixes must not match siblings, including SQL wildcard characters.
            local = base / "harness.sqlite"
            with sqlite3.connect(local) as db:
                db.executescript("""
                    CREATE TABLE projects(id TEXT,path TEXT);
                    CREATE TABLE tasks(id TEXT,project TEXT,title TEXT,engine TEXT,stage TEXT,status TEXT,updated INTEGER);
                    CREATE TABLE agent_runs(id INTEGER,task TEXT,role TEXT,engine TEXT,state TEXT,started INTEGER,
                                            ended INTEGER,objective TEXT);
                    CREATE TABLE events(id INTEGER,task TEXT,at INTEGER,kind TEXT,detail TEXT);
                    CREATE TABLE mcp_clients(project TEXT,client TEXT,seen INTEGER,ended INTEGER,last_call INTEGER);
                    CREATE TABLE agent_mcp(task TEXT,engine TEXT,server TEXT,status TEXT,tool TEXT,observed INTEGER);
                """)
                now = int(time.time() * 1000)
                db.executemany("INSERT INTO projects VALUES(?,?)", [("p", str(root / "app")), ("q", str(root) + "-other")])
                for project in ["p", "q"]:
                    db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?)",
                               (project, project, project + "<work>", "codex", "plan", "question", now))
                    db.execute("INSERT INTO agent_runs VALUES(1,?,'planner','codex','ok',?,?,'inspect')",
                               (project, now, now))
                    db.execute("INSERT INTO events VALUES(1,?,?,'plan','reviewed')", (project, now))
                    db.execute("INSERT INTO agent_mcp VALUES(?,'codex',?,'used','search',?)",
                               (project, project + "-server", now))
                    db.execute("INSERT INTO mcp_clients VALUES(?,?,?,NULL,?)", (project, project + "-client", now, now))
                db.execute("INSERT INTO mcp_clients VALUES('p','old-client',?,NULL,NULL)", (now - 60000,))
            subprocess.run([sys.executable, str(CLI), "init", "--scan-only", "."], cwd=root,
                           stdout=subprocess.DEVNULL, check=True)
            event = dict(hook_event_name="PreToolUse", turn_id="turn", session_id="abc", cwd=str(root),
                         tool_name="mcp__wiki__search", tool_input={"key": "unused-secret"})
            subprocess.run([sys.executable, str(CLI.with_name("worker_hook.py"))], input=json.dumps(event),
                           text=True, cwd=root, check=True)
            server = subprocess.Popen([sys.executable, str(CLI), "dashboard", "--port", "0"], cwd=root, text=True,
                                      env={**os.environ, "HARNESS_HOME": str(base)}, stdout=subprocess.PIPE)
            try:
                url = server.stdout.readline().split(" · ")[1]
                def get(path):
                    with urlopen(url + path, timeout=3) as res:
                        return res.read().decode()

                self.assertIn("p&lt;work&gt;", get("active?live=1"))
                self.assertNotIn("q&lt;work&gt;", get(""))
                self.assertNotIn("p&lt;work&gt;", get("?q=missing"))
                self.assertIn("reviewed", get("task?id=p"))
                with self.assertRaises(HTTPError) as error:
                    get("task?id=q")
                self.assertEqual(error.exception.code, 404)
                self.assertIn("inspect", get("agents?source=harness"))
                self.assertIn("wiki", get("agents?q=mcp__wiki"))
                self.assertIn('status offline', get("mcp"))
                self.assertIn('status connected', get("mcp"))
                self.assertIn("wiki", get("mcp"))
                self.assertIn("p-server", get("mcp?source=harness"))
                self.assertNotIn("q-server", get("mcp?source=harness"))
                self.assertNotIn("unused-secret", get("agents"))
                self.assertIn(str(local), get("sources"))
            finally:
                server.terminate()
                server.wait(timeout=5)
                server.stdout.close()
