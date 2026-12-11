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

                self.assertIn('href="/catalog"', get("active"))
                catalog = get("catalog")
                self.assertIn("리뷰 에이전트", catalog)
                self.assertIn("변경된 코드·명세·계획", catalog)
                filtered = get("catalog?group=skills&q=orchestrate")
                self.assertIn("세션 조정", filtered)
                self.assertNotIn("GitHub PR 리뷰", filtered)
                bug_flow = get("catalog?group=workflows&q=bug-fix")
                for text in ("결함을 재현", "버그 분석 에이전트", "원인 분석 스킬", "API·로직 설계 (조건부)", "품질 검증 에이전트"):
                    self.assertIn(text, bug_flow)
                self.assertIn("사용자 승인", get("catalog?group=workflows&q=decision-resolution"))
                self.assertIn("자동 처리", get("catalog?group=workflows&q=issue-create"))
                self.assertIn("SubagentStop", get("catalog?group=hooks"))
                self.assertIn("worker_hook.py", get("catalog?group=scripts"))
                with self.assertRaises(HTTPError) as missing_group:
                    get("catalog?group=unknown")
                self.assertEqual(missing_group.exception.code, 404)
                self.assertFalse((root / ".blue-harness/runtime").exists())

                def workflow(*args):
                    return subprocess.check_output([sys.executable, str(CLI), "workflow", *args], cwd=root, text=True)

                run_id = "orca:run/1"
                request = ("GitHub #3 구현. 선행 #2 로컬 커밋 기준. docs/api.md 문서 기준. "
                           "스튜디오에서 작품 등록과 편집을 구현한다. "
                           "기존 인증 조건을 검증하고 모바일 회차 검토 흐름을 보존한다.\n"
                           "후속검색키 <테스트> <!-- blue-harness:trace -->")
                workflow("orca-run", "run/1", "--event", "started", "--task", request,
                         "--issue-url", "https://github.com/demo/app/issues/3")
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
                for needle in ["3", "#3", "https://github.com/demo/app/issues/3", "demo/app#3"]:
                    self.assertIn(title, get("history?" + urlencode({"q": needle})))
                for needle in ["2", "#82", "#30", "other/app#3"]:
                    self.assertNotIn(title, get("history?" + urlencode({"q": needle})))
                workflow("orca-run", "run/4", "--event", "started", "--task", "이슈 #4 구현. 선행 #3 참고",
                         "--issue-url", "https://github.com/demo/app/issues/4")
                workflow("orca-run", "unlinked", "--event", "completed", "--task", "문서에서 이슈 #3 참고")
                filtered = get("history?q=3")
                self.assertNotIn("선행 #3 참고", filtered)
                self.assertNotIn("문서에서 이슈", filtered)
                self.assertIn(">#3</td>", filtered)
                self.assertIn("선행 #3 참고", get("history?q=4"))
                def search(field, q):
                    return get("history?" + urlencode(dict(field=field, q=q)))
                self.assertIn("선행 #3 참고", search("title", "#3"))
                self.assertNotIn("선행 #3 참고", search("issue", "#3"))
                self.assertNotIn(title, search("title", "후속검색키"))
                self.assertNotIn(title, search("issue", "구현"))
                self.assertNotIn("선행 #3 참고", search("linked", "3"))
                issue3 = "https://github.com/demo/app/issues/3"
                issue4 = "https://github.com/demo/app/issues/4"
                workflow("issue-link", issue3, "subissue", issue4)
                related = search("linked", "demo/app#3")
                self.assertIn("demo/app#3의 하위 이슈", related)
                self.assertIn("선행 #3 참고", related)
                self.assertNotIn(title, related)
                self.assertIn("demo/app#4의 상위 이슈", search("linked", "4"))
                workflow("issue-link", issue3, "subissue", issue4, "--remove")
                workflow("issue-link", issue4, "related", issue3)
                self.assertIn("demo/app#3의 관련 이슈", search("linked", "3"))
                workflow("issue-link", issue3, "related", issue4, "--remove")
                self.assertNotIn("선행 #3 참고", search("linked", "3"))
                workflow("announce", "implementation", "--step", "implement", "--dispatch", "dev-4",
                         "--event", "started", "--run-id", "run/4", "--runtime", "codex")
                totals = get("active?" + urlencode({"run": "blue/" + run_id}))
                self.assertIn("<strong>3</strong><small>워크스페이스 전체 · 선택한 실행 2개", totals)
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

    def test_review_handoff_uses_completion_before_assignment(self):
        from unittest.mock import patch
        with patch.object(sys, "path", [str(CLI.parent), *sys.path]):
            import dashboard
            import monitor
            import workers

        events = []
        def event(key, role, step, state, kind="cli"):
            record = dict(worker=key, parent="run1", kind=kind, role=role, step=step,
                          skill="code-review" if role == "reviewer" else "implement-step")
            events.append("[2026-12-12T00:00:00+00:00] run1 implementation | " + workers.message(record, state))

        event("a", "developer", "implement", "오케스트레이터 배정")
        event("a", "developer", "implement", "완료 · 수정")
        event("b", "reviewer", "review", "오케스트레이터 배정")
        event("child", "reviewer", "review", "시작", kind="native")
        event("b", "reviewer", "review", "재작업 → 구현")
        event("c", "developer", "implement", "오케스트레이터 배정")
        run = dict(id="run1", history=[dict(worker="a", status="ok"), dict(worker="b", status="rework")])
        observed = monitor.blue_workers(events)
        dashboard.worker_outcomes(run, observed)
        view = dashboard.stage_timeline(run, observed)
        self.assertIn("자동 재작업", view)
        events[4] = events[4].replace("재작업 → 구현", "사람 승인 요청")
        paused = monitor.blue_workers(events)
        dashboard.worker_outcomes(run, paused)
        self.assertEqual(paused["b"]["outcome"], "question_pending")
        self.assertEqual(view.count("<li>"), 3)
        self.assertIn("검토 대상 · 1번 구현 결과", view)
        self.assertIn("2번 리뷰의 수정 요청 반영", view)
        # Even with equal timestamps, a later completion cannot establish a prior handoff.
        events[1], events[2] = events[2], events[1]
        self.assertNotIn("검토 대상", dashboard.stage_timeline(run, monitor.blue_workers(events)))

    def test_blocked_attempt_reports_reason_after_resume(self):
        from unittest.mock import patch
        with patch.object(sys, "path", [str(CLI.parent), *sys.path]):
            import dashboard
        worker = dict(id="one", step="implement", state="ended", detail="실행 종료")
        dashboard.worker_outcomes(dict(history=[
            dict(worker="one", step="implement", status="blocked", summary="구현 완료. 서버 실행이 EPERM으로 실패했다."),
            dict(step="implement", status="user", summary="별도 환경에서 검증 완료")]), {"one": worker})
        self.assertEqual(worker["outcome"], "blocked")
        note = dashboard.outcome_note(worker)
        self.assertIn("차단 사유</b> 서버 실행이 EPERM으로 실패했다.", note)
        self.assertIn("재개됨", note)
        self.assertIn("별도 환경에서 검증 완료", note)

    def test_nested_inventory_menus_and_scopes(self):
        from unittest.mock import patch
        paths = patch.object(sys, "path", [str(CLI.parent), *sys.path])
        paths.start()
        self.addCleanup(paths.stop)
        import dashboard
        import workspace
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for path, text in {"AGENTS.md": "공통 작업 규칙", "app/ui/CLAUDE.md": "화면 검증 규칙",
                               "app/.claude/agents/reviewer.md": "---\nname: reviewer\ndescription: 변경분을 검토한다.\n---",
                               "app/api/rules.md": "서버 검증 규칙", "app/.github/ISSUE_TEMPLATE/bug.yml": "name: 오류",
                               "app/.claude/settings.json": '{"hooks":{"PreToolUse":[{"matcher":"Edit"}]},"env":{"secret":"private-value"}}'}.items():
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            workspace.initialize(root)
            view = dashboard.profile_view(root, "guides", {"scope":"app/ui/forms"}, 1)
            self.assertIn("공통 작업 규칙", view)
            self.assertIn("화면 검증 규칙", view)
            self.assertNotIn("서버 검증 규칙", view)
            self.assertNotIn('href="/profile/policies"', view)
            self.assertIn('href="/profile/issues"', view)
            hooks = dashboard.profile_view(root, "hooks", {}, 1)
            self.assertNotIn('href="/profile/projects"', view)
            self.assertNotIn('href="/profile/documents"', view)
            self.assertIn("도구 호출 전 훅", hooks)
            self.assertIn("적용 대상: Edit", hooks)
            self.assertIn("PreToolUse", hooks)
            agents = dashboard.profile_view(root, "agents", {"q": "리뷰 에이전트"}, 1)
            self.assertIn("변경분을 검토한다.", agents)
            self.assertIn("reviewer.md", agents)
            self.assertNotIn("private-value", hooks)
            (root / "app/ui/CLAUDE.md").unlink()
            workspace.initialize(root)
            self.assertNotIn("화면 검증 규칙", dashboard.profile_view(root, "guides", {}, 1))

    def test_cached_github_label_translations_follow_the_source(self):
        from unittest.mock import patch
        with patch.object(sys, "path", [str(CLI.parent), *sys.path]), tempfile.TemporaryDirectory() as folder:
            import dashboard
            import workspace
            root = Path(folder).resolve()
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "remote", "add", "origin", "https://github.com/example/app.git"], cwd=root, check=True)
            snapshot = {"labels": {"items": [{"name": "bug", "description": "Something isn't working"},
                                             {"name": "triage-x", "description": "Needs owner"}]}}
            with patch("inventory.fetch_github", return_value=snapshot):
                index = workspace.initialize(root, github=True)
            entry = next(r for r in index["inventory"]["records"] if r["path"] == "triage-x")
            entry["korean"] = {"name": "담당 배정", "description": "담당자를 정할 때 붙입니다."}
            index_path = root / ".blue-harness/workspace.json"
            index_path.write_text(json.dumps(index))
            workspace.initialize(root)
            view = dashboard.profile_view(root, "issues", {"q": "버그"}, 1)
            self.assertIn("기대한 대로", view)
            self.assertNotIn("triage-x", view)
            self.assertIn("담당자를 정할 때", dashboard.profile_view(root, "issues", {"q": "담당 배정"}, 1))
            snapshot["labels"]["items"][1]["description"] = "새 용도"
            with patch("inventory.fetch_github", return_value=snapshot):
                workspace.initialize(root, github=True)
            self.assertNotIn("담당 배정", dashboard.profile_view(root, "issues", {}, 1))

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
                db.execute("ALTER TABLE tasks ADD COLUMN source TEXT")
                db.execute("ALTER TABLE projects ADD COLUMN repo TEXT")
                db.execute("UPDATE tasks SET source='#124'")
                db.execute("UPDATE projects SET repo='local/app'")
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
                scoped = get("history?" + urlencode({"q": "local/app#124"}))
                self.assertIn("p&lt;work&gt;", scoped)
                self.assertNotIn("q&lt;work&gt;", scoped)
                self.assertNotIn("p&lt;work&gt;", get("history?q=12"))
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
