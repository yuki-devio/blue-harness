import inspect
import json
import os
import select
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/blue-harness"
CLI = PLUGIN / "scripts" / "blue.py"
def surface_matrix(spec):
    """Provide the same test journey on each platform, preserving the original mobile IDs."""
    spec["platform_scope"] = {k: dict(applies=True, source="view.html", reason="test mobile project")
                              for k in ("desktop-web", "mobile-web", "app")}
    originals = spec["states"]
    spec["states"] = []
    for prefix, platform in (("", "mobile-web"), ("pc-", "desktop-web"), ("app-", "app")):
        for original in originals:
            state = dict(original, platform=platform, id=prefix + original["id"],
                         logical_state=original["id"], screen_id="editor")
            state["transitions"] = [dict(edge, event="action-" + str(i), to=prefix + edge["to"])
                                    for i, edge in enumerate(original["transitions"])]
            if prefix:
                state.update(kind="new", viewport=[1280, 900] if prefix == "pc-" else [390, 844])
                state.pop("before", None)
            spec["states"].append(state)


STUB = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
''' + inspect.getsource(surface_matrix) + '''
text = sys.stdin.read()
context = next(json.loads(x) for x in text.splitlines() if x.startswith('{"task":'))
name = Path(sys.argv[0]).name
log = Path(os.environ["TRACE"])
with log.open("a") as f:
    f.write(json.dumps([name, str(Path.cwd()), context]) + "\\n")
if "files" in context and "source_directory" in context and os.environ.get("PARALLEL_MARKERS"):
    import time
    role = json.loads(os.environ["BLUE_HARNESS_OBSERVER"])["worker"]["role"]
    marks = Path(os.environ["PARALLEL_MARKERS"])
    marker = context["task"] if "PARALLEL_TASK_NAMES" in os.environ else role
    expected = os.environ.get("PARALLEL_TASK_NAMES", "backend,frontend,app").split(",")
    (marks / marker).touch()
    if os.environ.get("PARALLEL_WAIT_FOR_ANSWER"):
        if marker == "ask" and "resume" not in context:
            print(json.dumps({"status":"blocked", "summary":"확정된 다운로드 형식이 필요합니다."}))
            sys.exit()
        if marker == "ask":
            assert context["resume"]["answer"] == "CSV"
        expected.append("release")
    deadline = time.monotonic() + 12
    while not all((marks / r).exists() for r in expected):
        assert time.monotonic() < deadline
        time.sleep(.05)
    for filename in context["files"]:
        (Path.cwd() / filename).write_text(role)
    print(json.dumps({"status":"ok", "summary":role}))
    sys.exit()
if os.environ.get("PAUSE_IMPL") and json.loads(os.environ["BLUE_HARNESS_OBSERVER"])["worker"]["step"] == "implement":
    import time
    marker = Path(os.environ["PAUSE_IMPL"])
    if not marker.exists():
        marker.touch()
        deadline = time.monotonic()+10
        while not marker.with_suffix(".release").exists() and time.monotonic()<deadline:
            time.sleep(.03)
queue = Path(os.environ["RESPONSES"])
items = json.loads(queue.read_text())
item = items.pop(0)
if "implementation_design" in context["step"] and item.get("status") == "ok":
    item.setdefault("flags", {"implementation_design": False, "implementation_plan": False}).setdefault("ui_review", False)
queue.write_text(json.dumps(items))
if "preview" in item:
    import subprocess
    spec = item.pop("preview")
    surface_matrix(spec)
    folder = Path(context["working_directory"])
    subprocess.run([sys.executable, context["capture_helper"], "--source", context["source_directory"],
                    "--html", "view.html", "--output", str(folder / "before.html")], check=True)
    (folder / "after.html").write_text("<html><body>변경된 폼</body></html>")
    (folder / "screens.json").write_text(json.dumps(spec))
if item.pop("check_ui", False):
    preview = context["ui_preview"]
    item["validation"] = dict(revision=preview["revision"], guide_revision=context["style_guide"]["revision"],
        layout={k:dict(verdict="ok",hierarchy="복구 버튼과 닫기", geometry="360px 한 열", interaction="닫기 후 포커스 복귀")
                for k in context["review_scope"]["required"]},
        checks={k:"원본과 변경 후 입력 상태 비교" for k in context["review_scope"]["required"]},
        comparisons=[dict(service="GOV.UK", source="https://design-system.service.gov.uk/components/text-input/", observation="오류를 입력 위에 배치한다.")],
        findings=[dict(state="error", problem="오류 상태에서 버튼과 겹침", fix="그룹 간격 토큰 적용")] if item["status"] == "rework" else [])
if "sync_file" in item:
    (Path(context["working_directory"]) / item.pop("sync_file")).write_text("승인 상태 반영")
if "edit" in item:
    Path(context["policy"]["source"]).write_text(item.pop("edit"))
if "repair" in item:
    Path("version.txt").write_text(item.pop("repair"))
if json.loads(os.environ["BLUE_HARNESS_OBSERVER"]).get("compare_outputs"):
    import subprocess
    if item.pop("inspect", False):
        cmd = "python3 check.py"
        probe = subprocess.run(["python3", "check.py"], capture_output=True, text=True)
        actual = probe.stdout.strip()
        item["comparisons"] = [dict(case="empty", input="fixture-empty", environment="local", expected="400",
            actual=item.pop("claim", actual), command=cmd)]
        if name == "codex":
            print(json.dumps(dict(type="item.completed", item=dict(type="command_execution",command=cmd,
                aggregated_output=probe.stdout,exit_code=probe.returncode))))
        else:
            print(json.dumps(dict(type="assistant",message=dict(content=[dict(type="tool_use",id="probe",
                name="Bash",input=dict(command=cmd))]))))
            print(json.dumps(dict(type="user",message=dict(content=[dict(type="tool_result",tool_use_id="probe",
                content=probe.stdout,is_error=bool(probe.returncode))]))))
    if name == "codex":
        print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=json.dumps(item)))))
    else:
        print(json.dumps(dict(type="result",result=json.dumps(item))))
else:
    print(json.dumps(item))
'''


def answer(status="ok", **fields):
    return {"status": status, "summary": fields.pop("summary", "단계 검증 결과"), **fields}


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "suite"
        self.docs = self.root / "product"
        self.app = self.root / "app"
        self.docs.mkdir(parents=True)
        self.app.mkdir()
        (self.docs / "terms.md").write_text("# 환불 정책\n7일")
        (self.app / "package.json").write_text("{}")
        self.queue = base / "answers"
        self.trace = base / "trace"
        self.notices = base / "notices"
        for name in ("claude", "codex"):
            stub = base / name
            stub.write_text(STUB)
            stub.chmod(0o755)
        gh = base / "gh"
        gh.write_text('#!/bin/sh\necho "$GH_ISSUE_FIXTURE"\n')
        gh.chmod(0o755)
        notify = base / "osascript"
        notify.write_text('#!/bin/sh\necho "$4" >> "$NOTICES"\n')
        notify.chmod(0o755)
        self.env = {**os.environ, "PATH": str(base) + os.pathsep + os.environ["PATH"],
                    "GH_ISSUE_FIXTURE": '{"labels":[],"assignees":[]}', "TRACE": str(self.trace), "RESPONSES": str(self.queue), "NOTICES": str(self.notices)}
        # Test hooks and workflow commands must write only to the fixture, even inside a real worker.
        for key in ("BLUE_HARNESS_CHILD", "BLUE_HARNESS_OBSERVER", "BLUE_HARNESS_SCOPE"):
            self.env.pop(key, None)
        self.env["BLUE_HARNESS_HOME"] = str(base / "profile-home")
        subprocess.run([sys.executable, str(CLI), "init", "--scan-only", str(self.root)], cwd=self.app,
                       env=self.env, check=True, stdout=subprocess.DEVNULL)
        (self.root / ".blue-harness/ownership.json").write_text(json.dumps(
            {"policies": {"환불": {"project": "product", "source": "product/terms.md"}}}, ensure_ascii=False))
        (self.root / ".blue-harness.json").write_text('{"agents":{"policy":"codex","qa":"codex"}}')

    def call(self, *args, check=True):
        return subprocess.run([sys.executable, str(CLI), "workflow", *args], cwd=self.root,
                              text=True, capture_output=True, env=self.env, check=check, timeout=30)

    def responses(self, *items):
        self.queue.write_text(json.dumps(items))

    def test_existing_review_guide_and_role_standards(self):
        (self.app / "REVIEW.md").write_text("R-7 · 알림 저장 원본을 확인한다.")
        (self.app / "model.md").write_text("사용자 단위와 주문 단위를 구분한다.")
        state = self.app / ".blue-harness"
        state.mkdir()
        (state / "rules.json").write_text(json.dumps({"roles": {"reviewer": {
            "instruction_files": ["model.md"]}}}))
        brief = json.loads(self.call("brief", "implementation", "--step", "review", "--project", "app").stdout)
        self.assertIn("4 · Critical", brief["instructions"])
        self.assertIn("테이블·컬럼", brief["instructions"])
        self.assertIn("미확인", brief["procedure"])
        refs = brief["project_rules"]["references"]
        self.assertIn("R-7", refs["REVIEW.md"])
        self.assertIn("주문 단위", refs["model.md"])
        qa = json.loads(self.call("brief", "implementation", "--step", "qa", "--project", "app").stdout)
        self.assertNotIn("project_rules", qa)
        self.responses(answer(), answer(), answer("rework", report={"F1": "기존 원본과 중복"}),
                       answer(), answer(), answer(evidence=["재실행 통과"]))
        run = json.loads(self.call("start", "implementation", "--project", "app", "--task", "설정 저장").stdout)
        self.assertEqual(run["state"], "completed")
        calls = [json.loads(line)[2] for line in self.trace.read_text().splitlines()]
        self.assertEqual(calls[2]["project_rules"], brief["project_rules"])
        self.assertEqual(calls[3]["prior"][-1]["report"]["F1"], "기존 원본과 중복")
        for role in (PLUGIN / "agents").glob("*.md"):
            self.assertIn("## 기본 평가 기준과 보고 형식", role.read_text(), role.name)

    def test_project_rules_are_identical_in_brief_and_worker_and_gate_handoff(self):
        state = self.app / ".blue-harness"
        state.mkdir()
        (self.app / "review.md").write_text("현상 → 원인 → 영향")
        (state / "rules.json").write_text(json.dumps({
            "common": {"instructions": ["모바일 팀 규칙"]},
            "workflows": {"implementation": {"instructions": ["호환성 확인"]}},
            "roles": {"reviewer": {"required_fields": ["재현"], "template": "기본 리뷰"}},
            "skills": {"code-review": {"instructions": ["최소 입력 제시"]}},
            "steps": {"implementation/review": {"template_file": "review.md", "required_fields": ["영향"]}}
        }))
        brief = json.loads(self.call("brief", "implementation", "--step", "review", "--project", "app").stdout)
        rules = brief["project_rules"]
        self.assertEqual(rules["instructions"], ["모바일 팀 규칙", "호환성 확인", "최소 입력 제시"])
        self.assertEqual(rules["required_fields"], ["재현", "영향"])
        self.assertEqual(rules["template"], "현상 → 원인 → 영향")
        self.responses(answer(), answer(), answer(report={"재현": "빈 입력"}))
        failed = json.loads(self.call("start", "implementation", "--project", "app",
                                      "--task", "구현", check=False).stdout)
        self.assertEqual(failed["state"], "failed")
        self.assertIn("영향", failed["reason"])
        calls = [json.loads(line)[2] for line in self.trace.read_text().splitlines()]
        self.assertEqual(calls[-1]["project_rules"], rules)
        self.assertNotIn("required_fields", calls[0]["project_rules"])
        report = {"재현": "빈 입력", "영향": "앱 시작"}
        self.responses(answer(report=report), answer(evidence=["검사 통과"]))
        resumed = json.loads(self.call("resume", failed["id"], "--answer", "누락 항목 보완").stdout)
        self.assertEqual(resumed["state"], "completed")
        qa = json.loads(self.trace.read_text().splitlines()[-1])[2]
        self.assertEqual(qa["prior"][-1]["report"], report)
        self.assertEqual(qa["prior"][-1]["project_rules"], rules)
        incomplete = next(h for h in qa["prior"] if h["status"] == "incomplete_report")
        self.assertEqual(incomplete["report"], {"재현": "빈 입력"})
        self.assertNotIn("required_fields", qa["project_rules"])
        other = json.loads(self.call("brief", "policy-change", "--step", "review", "--topic", "환불",
                                     "--project", "app").stdout)
        self.assertNotIn("project_rules", other)
        draft = json.loads(self.call("brief", "policy-change", "--step", "issue-draft", "--topic", "환불",
                                     "--issue-project", "app").stdout)
        self.assertEqual(draft["project_rules"]["instructions"], ["모바일 팀 규칙"])
        brief_file = self.root / "brief.json"
        response = self.root / "response.json"
        brief_file.write_text(json.dumps(brief))
        cmd = [sys.executable, str(CLI), "rules", "check", "--brief", str(brief_file), "--result", str(response)]
        for result, expected in [(answer(), 1), (answer(report=report), 0), (answer(status="blocked"), 0)]:
            response.write_text(json.dumps(result))
            self.assertEqual(subprocess.run(cmd, cwd=self.root, capture_output=True).returncode, expected)

    def test_scoped_handoff_keeps_full_evidence_and_measures_worker_input(self):
        constraints = {"files": ["api/save.py · 저장 진입점"], "constraints": ["기존 ID 유지"], "checks": ["저장 회귀"]}
        long_report = {"detail": "과거의 프로젝트 조사 " * 1400}
        task = "저장 수정 " + "이슈 원문 " * 800
        self.responses(answer(handoff=constraints, report=long_report), answer(), answer(), answer(evidence=["확인"]))
        result = json.loads(self.call("start", "implementation", "--project", "app", "--task", task).stdout)
        self.assertEqual(result["state"], "completed")
        dev = json.loads(self.trace.read_text().splitlines()[1])[2]
        self.assertEqual(dev["prior"][0]["handoff"], constraints)
        self.assertNotIn("과거의 프로젝트 조사", json.dumps(dev, ensure_ascii=False))
        self.assertIn("report", dev["prior"][0]["read_fields"])
        self.assertLess(len(dev["task"]), len(task))
        for entry, field, expected in [(1, "report", long_report), (0, "task", task)]:
            self.assertEqual(json.loads(self.call("evidence", result["id"], "--entry", str(entry), "--field", field).stdout), expected)
        health = json.loads(self.call("health", "list").stdout)
        measure = next(m for m in health["recent_prompt_sizes"] if m["step"] == "implement")
        self.assertLess(measure["prior_bytes_sent"], measure["prior_bytes_in_full_history"])

    def test_health_candidates_reappear_on_check_and_keep_is_specific_to_text(self):
        global_dir = self.root.parent / "personal-codex"
        global_dir.mkdir()
        self.env["CODEX_HOME"] = str(global_dir)
        instruction = global_dir / "AGENTS.md"
        original = "Always read every file before implementation.\nDo not scan the entire codebase.\n"
        instruction.write_text(original)
        (self.app / "CLAUDE.md").write_text("@missing.md\n")
        self.responses(answer(), answer(), answer(), answer(evidence=["확인"]))
        started = json.loads(self.call("start", "implementation", "--project", "app", "--task", "개발").stdout)
        self.assertIn("health_notice", started)
        self.assertEqual(instruction.read_text(), original)
        rows = json.loads(self.call("health", "check").stdout)["findings"]
        row = next(r for r in rows if r["path"] == str(instruction))
        self.assertEqual(row["line"], 1)
        self.assertTrue(any(r["path"] == "app/CLAUDE.md" for r in rows))
        self.call("health", "keep", row["id"])
        self.responses(answer(summary="유지한 지침과 깨진 참조를 확인했습니다."))
        audited = json.loads(self.call("start", "health-check", "--task", "점검").stdout)
        self.assertIn("깨진 참조", audited["health_report"])
        data = json.loads(self.trace.read_text().splitlines()[-1])[2]["health"]["findings"]
        self.assertEqual(next(r for r in data if r["id"] == row["id"])["decision"], "keep")
        instruction.write_text("Analyze the whole repository on each task.\n")
        self.assertTrue(any(r["decision"] == "open" and r["path"] == str(instruction)
                            for r in json.loads(self.call("health", "check").stdout)["findings"]))

    def test_personal_issue_classification_survives_init_and_is_scoped(self):
        rule = self.app / ".blue-harness"
        rule.mkdir()
        (rule / "rules.json").write_text(json.dumps({"skills":{"issue-triage":{"instructions":["팀 마일스톤 확인"]}}}))
        subprocess.run([sys.executable, str(CLI), "rules", "set", "--personal", "--project", "app", "--scope",
                        "skills", "--name", "issue-triage"], input=json.dumps({"instructions":["화면 추가는 2차"]}),
                       text=True, cwd=self.root, capture_output=True, check=True)
        local = rule / "runtime/personal-rules.json"
        before = local.read_bytes()
        subprocess.run([sys.executable, str(CLI), "init", "--scan-only", "."], cwd=self.root, check=True, capture_output=True)
        self.assertEqual(before, local.read_bytes())
        brief = json.loads(self.call("brief", "issue-triage", "--step", "triage", "--project", "app").stdout)
        self.assertEqual(brief["project_rules"]["instructions"], ["팀 마일스톤 확인", "화면 추가는 2차"])
        self.assertNotIn("project_rules", json.loads(self.call("brief", "issue-triage", "--step", "triage", "--project", "product").stdout))
        self.responses(answer(summary="#12 2차 · 화면 추가"))
        res = json.loads(self.call("start", "issue-triage", "--project", "app", "--task", "내 작업 분류").stdout)
        self.assertIn("#12", res["issue_summary"])
        self.assertEqual(json.loads(self.trace.read_text().splitlines()[-1])[2]["project_rules"], brief["project_rules"])

    def test_orca_brief_and_all_workflow_definitions(self):
        names = json.loads(self.call("list").stdout)
        self.assertEqual(set(names), {"health-check", "issue-triage", "feature-request", "policy-change", "technical-change", "implementation",
                                      "regression-test", "bug-fix", "decision-resolution", "issue-create", "recovery", "investigation", "ui-review"})
        for name in names:
            self.assertTrue(json.loads(self.call("show", name).stdout))
        brief = json.loads(self.call("brief", "policy-change", "--step", "policy", "--topic", "환불").stdout)
        self.assertEqual((brief["runtime"], brief["working_directory"], brief["skill"]),
                         ("codex", str(self.docs), "policy-change"))
        self.assertIn("정책", brief["instructions"])
        self.assertFalse(self.trace.exists())
        self.assertFalse((self.root / ".blue-harness/runtime").exists())
        self.call("notify", "on")
        notice = self.call("announce", "policy-change", "--step", "policy", "--dispatch", "fixture-dispatch",
                           "--runtime", "codex", "--event", "started").stdout
        self.assertIn("정책 변경 워크플로우", notice)
        self.assertIn("Orca 시작 · 배정 fixture-dispatch", notice)
        self.assertIn("정책 원본 편집 에이전트 (policy) · 정책 편집 스킬 (policy-change) · Codex", notice)
        self.assertEqual(json.loads(self.call("status").stdout), [])
        self.assertFalse(self.trace.exists())

    def test_follow_before_first_run_and_orca_journal(self):
        self.assertIn("실행이 없습니다", self.call("journal").stdout)
        with subprocess.Popen([sys.executable, str(CLI), "workflow", "watch", "--follow"], cwd=self.root,
                              env=self.env, stdout=subprocess.PIPE, text=True) as process:
            try:
                self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                self.assertIn("관찰 중", process.stdout.readline())
                for event in ("started", "completed"):
                    self.call("announce", "implementation", "--step", "review", "--run-id", "run1",
                              "--dispatch", "d1", "--runtime", "codex", "--event", event)
                self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                self.assertIn("orca:run1 · 변경분 리뷰 단계 · Orca 시작", process.stdout.readline())
                self.assertIn("리뷰 에이전트 (reviewer) · 변경분 리뷰 스킬 (code-review) · Codex", process.stdout.readline())
                text = self.call("journal", "orca:run1").stdout
                self.assertLess(text.index("Orca 시작"), text.index("Orca 완료"))
                self.assertEqual(text.count("코드 또는 문서 변경을 독립적으로 검토"), 1)
                self.assertEqual(text, self.call("journal").stdout)
            finally:
                process.terminate()

    def test_native_worker_hooks_from_linked_tree(self):
        subprocess.run(["git", "init", "-q"], cwd=self.app, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "init"],
                       cwd=self.app, check=True)
        outside = self.root.parent / "linked tree"
        subprocess.run(["git", "worktree", "add", "-qb", "review-test", str(outside)], cwd=self.app, check=True)
        hooks = json.loads((PLUGIN / "hooks/hooks.json").read_text())["hooks"]
        for name, worker, extras in [
            ("SubagentStart", "w1", {}), ("SubagentStart", "w2", {}),
            ("PreToolUse", "w2", {"tool_name": "Bash", "tool_input": {"command": "pytest private-value"}}),
            ("PreToolUse", "w1", {"tool_name": "Read", "tool_input": {"file_path": "docs/policy.md"}}),
            ("SubagentStop", "w1", {"last_assistant_message": "private-value"})]:
            event = dict(cwd=str(outside), session_id="s1", hook_event_name=name, agent_id=worker,
                         agent_type="blue_reviewer", **extras)
            result = subprocess.run(["sh", "-c", hooks[name][0]["hooks"][0]["command"]], cwd=outside,
                                    env={**self.env, "CLAUDE_PLUGIN_ROOT": str(PLUGIN), "PLUGIN_ROOT": str(PLUGIN)},
                                    text=True, input=json.dumps(event), capture_output=True, check=True)
            self.assertEqual((result.stdout, result.stderr), ("", ""))
        journal = self.call("journal", "session:s1").stdout
        self.assertIn("네이티브 서브에이전트 w1 · 상위 s1", journal)
        self.assertIn("네이티브 서브에이전트 w2 · 상위 s1", journal)
        self.assertIn("별도 워크트리 " + str(outside) + " · review-test", journal)
        self.assertIn("파일 읽기 (Read) · docs/policy.md", journal)
        self.assertIn("셸 명령 실행 (Bash) · 테스트 실행", journal)
        self.assertNotIn("private-value", journal)
        self.assertFalse((outside / ".blue-harness/runtime").exists())

    def test_orca_worker_progress(self):
        args = ["announce", "implementation", "--step", "review", "--run-id", "o7",
                "--dispatch", "d8", "--runtime", "claude", "--event", "progress"]
        self.assertNotEqual(self.call(*args, check=False).returncode, 0)
        self.call(*args, "--worker-directory", str(self.app), "--message", "환불 경계값 검사 중")
        journal = self.call("journal", "orca:o7").stdout
        self.assertIn("Orca 워커 d8 · 상위 o7", journal)
        self.assertIn("환불 경계값 검사 중", journal)
        self.assertIn(str(self.app), journal)

    def test_routed_policy_workflow_and_events(self):
        self.call("notify", "on")
        self.responses(answer(route="policy-change", topic="환불"), answer(flags={"design": False, "plan": False}),
                       answer(edit="# 환불 정책\n14일"), answer(), answer(), answer())
        result = json.loads(self.call("start", "auto", "--task", "환불 기간을 14일로", "--host", "claude").stdout)
        self.assertEqual(result["state"], "completed")
        calls = [json.loads(line) for line in self.trace.read_text().splitlines()]
        self.assertEqual(calls[2][0:2], ["codex", str(self.docs)])
        self.assertIn("14일", (self.docs / "terms.md").read_text())
        events = self.call("watch", result["id"]).stdout
        self.assertIn("기획·명세 에이전트 (specification) · 영향 분석 스킬 (impact-analysis) · Claude Code", events)
        self.assertIn("정책·기능·설계 변경의 영향 범위를", events)
        self.assertIn("업무 분류 에이전트 (router) · 지정 스킬 없음", events)
        self.assertIn("정책 편집 스킬 (policy-change) · Codex", events)
        self.assertIn("기술 설계 단계 조건에 따라 생략", events)
        self.assertIn("로컬 워크플로우 완료", events)
        journal = self.call("journal", result["id"]).stdout
        self.assertIn("        - **정책 원본 편집 에이전트**", journal)
        for detail in ["policy-change", "정책 편집 스킬 (policy-change) · Codex", "환불 기간을 14일로",
                       "기술 설계 단계 조건에 따라 생략", "단계 결과", "completed"]:
            self.assertIn(detail, journal)
        if sys.platform == "darwin":
            self.assertTrue(self.notices.exists())

    def test_decision_wait_resume_and_cancel(self):
        self.responses(answer())
        run = json.loads(self.call("start", "decision-resolution", "--topic", "환불", "--task", "대표 권한").stdout)
        self.assertEqual(run["state"], "waiting")
        refused = self.call("resume", run["id"], "--answer", "확인 중", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.responses(answer(flags={"design": True, "plan": True}), *[answer() for _ in range(6)])
        result = json.loads(self.call("resume", run["id"], "--answer", "대표만 허용", "--approve").stdout)
        self.assertEqual(result["state"], "completed")
        state = json.loads(self.call("status", run["id"]).stdout)
        self.assertIn("대표만 허용", str(state["history"]))
        self.responses(answer(status="blocked"))
        blocked = json.loads(self.call("start", "implementation", "--task", "작업").stdout)
        self.assertEqual(json.loads(self.call("cancel", blocked["id"], "--reason", "사용자 취소").stdout)["state"],
                         "cancelled")
        self.assertNotEqual(self.call("resume", blocked["id"], "--answer", "retry", check=False).returncode, 0)

    def test_independent_routes_overlap_and_shared_qa_serializes(self):
        from concurrent.futures import ThreadPoolExecutor

        subprocess.run(["git", "init", "-q"], cwd=self.app, check=True)
        template = self.app / ".github/ISSUE_TEMPLATE/bug.md"
        template.parent.mkdir(parents=True)
        template.write_text("# 팀 결함 양식")
        subprocess.run(["git", "add", "."], cwd=self.app, check=True)
        subprocess.run(["git", "-c", "user.name=Harness", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], cwd=self.app, check=True)
        subprocess.run([sys.executable, str(CLI), "init", "--scan-only", "."], cwd=self.root,
                       check=True, stdout=subprocess.DEVNULL)
        brief = json.loads(self.call("brief", "implementation", "--step", "qa", "--project", "app").stdout)
        self.assertEqual(brief["project"]["conventions"]["issue_templates"], ["app/.github/ISSUE_TEMPLATE/bug.md"])
        runner = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
context = next(json.loads(x) for x in sys.stdin if x.startswith('{"task":'))
role = json.loads(os.environ['BLUE_HARNESS_OBSERVER'])['worker']['role']
base = Path(os.environ['TRACE']).parent
task = context['task']
if role in ('router','reviewer'):
    (base / (role + task)).touch()
    for _ in range(200):
        if all((base / (role + t)).exists() for t in ('first', 'second')):
            break
        time.sleep(.025)
    else:
        sys.exit(2)
if role == 'qa':
    assert context['qa_resource'] == 'dev'
    lock = base / 'qa-busy'
    lock.touch(exist_ok=False)
    time.sleep(.35)
    lock.unlink()
print(json.dumps(dict(status='ok',summary='done',route='implementation',flags=dict(implementation_design=False,implementation_plan=False,ui_review=False),evidence=['checked'])))
"""
        for name in ["claude", "codex"]:
            (self.trace.parent / name).write_text(runner)

        def start(task):
            result = self.call("start", "auto", "--project", "app", "--worktree", "--task", task,
                               "--qa-resource", "dev", check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(start, ["first", "second"])
        self.assertEqual([first["state"], second["state"]], ["completed", "completed"])
        self.assertNotEqual(first["directory"], second["directory"])
        for run in [first, second]:
            self.assertIn("공용 QA 환경 확보 · dev", self.call("journal", run["id"]).stdout)

    def test_rework_escalation_requires_approval_including_legacy_waits(self):
        self.responses(answer(), *[a for _ in range(4) for a in (answer(), answer("rework"))])
        run = json.loads(self.call("start", "implementation", "--task", "리뷰 재작업").stdout)
        self.assertEqual(run["state"], "waiting")
        self.assertTrue(run["approval"])
        key = run["id"]
        self.assertIn("질문 전달 대기", self.call("journal", key).stdout)
        before = self.trace.read_text()
        for legacy in (False, True):
            if legacy:
                with sqlite3.connect(self.root / ".blue-harness/runtime/workflows.sqlite3") as db:
                    db.execute("UPDATE runs SET data=json_remove(data,'$.approval') WHERE id=?", (key,))
            blocked = self.call("resume", key, "--answer", "상위 세션 검사 통과", check=False)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("--approve", blocked.stderr)
            self.assertEqual(self.trace.read_text(), before)
            self.assertTrue(json.loads(self.call("status", key).stdout)["resume_requires_approval"])
        self.responses(answer(), answer(), answer(evidence=["tests passed"]))
        resumed = json.loads(self.call("resume", key, "--approve", "--answer", "재리뷰 승인").stdout)
        self.assertEqual(resumed["state"], "completed")
        history = json.loads(self.call("status", key).stdout)["history"]
        self.assertTrue(next(item for item in history if item["status"] == "user")["approved"])

    def test_worktree_rework_and_qa_evidence(self):
        subprocess.run(["git", "init", "-q"], cwd=self.app, check=True)
        subprocess.run(["git", "add", "package.json"], cwd=self.app, check=True)
        subprocess.run(["git", "-c", "user.name=Harness", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], cwd=self.app, check=True)
        self.responses(answer(), answer(), answer(status="rework"), answer(), answer(), answer())
        run = json.loads(self.call("start", "implementation", "--worktree", "--project", "app",
                                   "--task", "기능 구현", check=False).stdout)
        self.assertEqual(run["state"], "failed")
        self.assertIn("QA", run["reason"])
        self.assertNotEqual(Path(run["directory"]), self.app)
        self.responses(answer(evidence=["테스트 3개 통과"]))
        resumed = json.loads(self.call("resume", run["id"], "--answer", "재검증").stdout)
        self.assertEqual(resumed["state"], "completed")
        state = json.loads(self.call("status", run["id"]).stdout)
        journal = self.call("journal", run["id"]).stdout
        self.assertIn("별도 워크트리 " + run["directory"], journal)
        self.assertIn("blue/" + run["id"], journal)
        worker = state["history"][-1]["worker"]
        view = self.call("watch", run["id"], "--worker", worker).stdout
        self.assertIn("별도 CLI 워커 " + worker, view)
        self.assertIn("품질 검증 단계 · 완료", view)
        self.assertNotIn("개발 에이전트", view)
        self.assertEqual(state["reworks"], 1)
        self.assertEqual(state["history"][-1]["evidence"], ["테스트 3개 통과"])

    def test_approved_policy_detour_posts_to_existing_issue_before_developer(self):
        self.responses(answer(), answer("decision", decision_kind="policy", policy_topic="환불"))
        state = json.loads(self.call("start", "implementation", "--project", "app", "--task", "환불 처리",
                                     "--issue-url", "https://github.com/demo/project/issues/9").stdout)
        run = state["id"]
        self.assertEqual(state["state"], "waiting")
        self.assertNotEqual(self.call("resume", run, "--answer", "14일", check=False).returncode, 0)
        gh = self.root.parent / "gh"
        notes = self.root.parent / "notes.json"
        gh.write_text("""#!/usr/bin/env python3
import json,sys,os
from pathlib import Path
path = Path(os.environ['NOTE_FILE'])
endpoint = sys.argv[4]
if endpoint == 'user':
    data = {'id':1}
elif endpoint.endswith('/issues/9'):
    data = {'number':9}
elif '--paginate' in sys.argv:
    data = [[json.loads(path.read_text())]] if path.exists() else [[]]
else:
    assert endpoint.endswith('/issues/9/comments')
    data = dict(json.load(sys.stdin), user={'id':1}, html_url='https://github.com/demo/project/issues/9#comment')
    path.write_text(json.dumps(data))
    sys.exit(1)  # Simulate a lost response after GitHub accepted the comment.
print(json.dumps(data))
""")
        gh.chmod(0o755)
        self.env["NOTE_FILE"] = str(notes)
        self.responses(answer(flags={"design": False, "plan": False}), answer(edit="14일"),
                       answer(), answer())
        failed = json.loads(self.call("resume", run, "--approve", "--answer", "14일", check=False).stdout)
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["current"]["step"], "policy-handoff")
        self.assertIn("14일", json.loads(notes.read_text())["body"])
        self.responses(answer(), answer(), answer(evidence=["14일 경계 검사"]))
        done = json.loads(self.call("resume", run, "--answer", "댓글 게시 결과 재확인").stdout)
        self.assertEqual((done["state"], done["workflow"]), ("completed", "implementation"))
        calls = [json.loads(line) for line in self.trace.read_text().splitlines()]
        self.assertEqual([c[1] for c in calls], [str(self.app)]*2 + [str(self.docs)]*4 + [str(self.app)]*3)
        applied = calls[-3][2]["applied_policies"][0]
        self.assertEqual((applied["decision"], applied["source"]), ("14일", str(self.docs / "terms.md")))
        self.assertTrue(applied["issue_comment"].endswith("#comment"))
        path = Path(done["journal_path"])
        self.assertEqual(str(path), state["journal_path"])
        saved = path.read_text()
        tree = saved.split("## 실행 및 인계 구조", 1)[1].split("## 실행 순서", 1)[0]
        self.assertIn("    - **개발 에이전트**", tree)
        self.assertIn("        - **정책 변경 · 환불**", tree)
        self.assertIn("            - **정책 원본 편집 에이전트**", tree)
        self.assertIn("정책 인계 수신 · 14일", tree)
        self.assertIn("demo/project#9", tree)
        timeline = saved.split("## 실행 순서", 1)[1].split("## 단계 결과", 1)[0]
        order = ["개발 에이전트", "결정 필요", "사용자 정책 결정 승인 · 환불 · 14일",
                 "정책 원본 편집 에이전트", "리뷰 에이전트", "GitHub 결정 댓글 확인",
                 "개발 에이전트", "리뷰 에이전트", "품질 검증 에이전트"]
        offset = 0
        for text in order:
            offset = timeline.index(text, offset) + len(text)
        self.assertIn("14일 경계 검사", saved)
        self.assertEqual(timeline.count("GitHub 결정 댓글 확인"), 1)
        path.unlink()
        self.assertEqual(Path(self.call("journal", run, "--save").stdout.strip()), path)
        self.assertEqual(path.read_text(), saved)

    def test_verified_issue_event_updates_orca_document_once(self):
        run = "orca:test/7"
        self.call("announce", "implementation", "--step", "implement", "--runtime", "codex",
                  "--dispatch", "d7", "--run-id", "test/7", "--event", "started")
        folder = self.root / ".blue-harness/runtime/journals"
        doc, = folder.glob("*.md")
        gh = self.root.parent / "gh"
        gh.write_text("""#!/usr/bin/env python3
import json, sys
endpoint = sys.argv[4]
identifier = int(endpoint.split('/')[-1])
target = 'https://api.github.com/repos/owner/repo/issues/' + ('2' if identifier == 41 else '1')
if '/comments/' in endpoint:
    obj = dict(user={'login':'sam'}, issue_url=target, html_url='https://github.com/owner/repo/issues/1#issuecomment-43')
else:
    obj = dict(issue={'url':target}, event='unlabeled' if identifier == 42 else 'labeled',
               label={'name':'policy-review'}, actor={'login':'sam'})
print(json.dumps(dict(obj,id=identifier,created_at='2026-12-08T10:00:00Z')))
""")
        gh.chmod(0o755)
        args = ["issue-event", run, "--issue-url", "https://github.com/owner/repo/issues/1"]
        original = doc.read_text()
        self.assertNotEqual(self.call(*args, "--label-event-id", "41", check=False).returncode, 0)
        self.assertEqual(doc.read_text(), original)
        for num in (40, 42, 42):
            self.call(*args, "--label-event-id", str(num))
        self.call(*args, "--comment-id", "43")
        text = doc.read_text()
        self.assertEqual(text.count("라벨 추가 · policy-review"), 1)
        self.assertEqual(text.count("라벨 제거 · policy-review"), 1)
        self.assertIn("sam · 2026-12-08T10:00:00Z", text)
        self.assertIn("#issuecomment-43", text)
        self.assertEqual(Path(self.call("journal", run, "--save").stdout.strip()), doc)

    def test_policy_decision_during_qa_returns_to_developer_worktree(self):
        for project in (self.app, self.docs):
            subprocess.run(["git", "init", "-q"], cwd=project, check=True)
            subprocess.run(["git", "add", "."], cwd=project, check=True)
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=a@example.org",
                            "-c", "commit.gpgsign=false", "commit", "-qm", "initial"], cwd=project, check=True)
        self.responses(answer(), answer(), answer(), answer("decision", decision_kind="policy"))
        run = json.loads(self.call("start", "implementation", "--worktree", "--project", "app", "--task", "환불").stdout)
        previous_folder = run["directory"]
        self.assertNotEqual(self.call("resume", run["id"], "--approve", "--answer", "14일", check=False).returncode, 0)
        self.responses(answer(flags={"design": False, "plan": False}), answer(edit="14일"),
                       answer(), answer(), answer(), answer(), answer(evidence=["새 조건 검증"]))
        result = json.loads(self.call("resume", run["id"], "--approve", "--topic", "환불", "--answer", "14일").stdout)
        self.assertEqual(result["state"], "completed")
        calls = [json.loads(line) for line in self.trace.read_text().splitlines()]
        self.assertEqual(calls[-3][2]["step"], calls[1][2]["step"])
        self.assertEqual(calls[-3][1], previous_folder)
        edited = Path(calls[-3][2]["applied_policies"][0]["source"])
        self.assertNotEqual(edited.parent, Path(previous_folder))
        self.assertEqual(edited.read_text(), "14일")
        self.assertNotEqual((self.docs / "terms.md").read_text(), "14일")

    def test_ordinary_implementation_decision_resumes_same_step(self):
        self.responses(answer(), answer("decision"))
        run = json.loads(self.call("start", "implementation", "--project", "app", "--task", "구현").stdout)
        self.responses(answer(), answer(), answer(evidence=["OK"]))
        done = json.loads(self.call("resume", run["id"], "--approve", "--answer", "기존 구현 방식 유지").stdout)
        self.assertEqual(done["state"], "completed")
        self.assertTrue(all(json.loads(line)[1] == str(self.app) for line in self.trace.read_text().splitlines()))

    def test_investigation_finishes_without_implementation(self):
        brief = json.loads(self.call("brief", "investigation", "--step", "diagnose").stdout)
        self.assertEqual((brief["agent"], brief["skill"], brief["readonly"]),
                         ("bug-analysis", "root-cause-analysis", True))
        self.responses(answer())
        run = json.loads(self.call("start", "investigation", "--task", "CI 원인만 조사").stdout)
        self.assertEqual(run["state"], "completed")
        self.assertEqual(len(self.trace.read_text().splitlines()), 1)

    def test_project_plan_and_accepted_lessons_reach_next_local_worker(self):
        plan = [dict(task="요청 형식 적용", verify="경계 입력 확인")]
        lesson = dict(symptom="중복 요청", cause="키 누락", evidence="중복 입력 회귀 테스트", prevention="키 재전송 검사")
        self.responses(answer(flags={"implementation_design": True, "implementation_plan": False}),
                       answer(), answer(plan=plan), answer(), answer(), answer(evidence=["통과"], antipatterns=[lesson]))
        result = json.loads(self.call("start", "implementation", "--project", "app", "--task", "API 변경").stdout)
        state = json.loads(self.call("status", result["id"]).stdout)
        self.assertEqual(state["implementation_plan"], plan)
        self.assertEqual([v["step"] for v in state["history"]][:4],
                         ["preflight", "implementation-design", "implementation-plan", "implement"])
        entries = json.loads(self.call("knowledge", "list", "--project", "app").stdout)
        self.assertEqual(entries[0]["status"], "proposed")
        self.assertEqual(json.loads(self.call("knowledge", "list", "--project", "product").stdout), [])
        self.call("knowledge", "accept", entries[0]["id"], "--project", "app")
        self.responses(answer())
        self.call("start", "investigation", "--project", "app", "--task", "재현")
        context = json.loads(self.trace.read_text().splitlines()[-1])[2]
        self.assertEqual(context["verified_antipatterns"][0]["prevention"], lesson["prevention"])

    def test_ui_import_requires_supported_platforms_and_distinct_viewports(self):
        folder = self.root.parent / "coverage"
        folder.mkdir()
        (folder/"after.html").write_text("<p>충돌</p>")
        (self.app/"platforms.md").write_text("PC 웹과 모바일 웹에서 검토")
        state = dict(id="pc-error", screen_id="moderation", logical_state="error", platform="desktop-web", title="승인 충돌",
                     kind="new", after="after.html", viewport=[360, 900], description="복구", trigger="승인",
                     regions=[[2,2,40,10]], transitions=[])
        spec = dict(source_files=["platforms.md"], capture_evidence="project renderer", states=[state])
        def run():
            (folder/"screens.json").write_text(json.dumps(spec))
            return self.call("ui-import", "--source", str(self.app), "--directory", str(folder),
                             "--run-id", "screens", "--surface-mode", "all", check=False)
        self.assertNotEqual(run().returncode, 0)
        spec["platform_scope"] = {key:dict(applies=key!="app",source="platforms.md",reason="프로젝트 범위")
                                  for key in ("desktop-web", "mobile-web", "app")}
        self.assertNotEqual(run().returncode, 0)
        spec["states"].append(dict(state, id="phone-error", platform="mobile-web"))
        self.assertNotEqual(run().returncode, 0)
        spec["states"].append(dict(state, id="app-error", platform="app"))
        self.assertNotEqual(run().returncode, 0)
        state.update(viewport=[1280,900])
        result = run()
        self.assertEqual(result.returncode, 0, result.stderr)
        board = Path(json.loads(result.stdout)["path"]).read_text()
        for title in ("PC 웹", "모바일 웹", "앱"):
            self.assertIn(title + " · 승인 충돌", board)
        self.assertIn('data-design-status="proposal"', board)
        self.assertEqual(board.count('data-screen-id="moderation"'), 3)
        app = spec["states"][-1]
        app["kind"] = "existing"
        self.assertNotEqual(run().returncode, 0)
        app["kind"] = "new"
        app["transitions"] = [dict(event="retry", action="재시도", to="pc-error")]
        self.assertNotEqual(run().returncode, 0)
        app["transitions"][0]["to"] = "app-error"
        self.assertNotEqual(run().returncode, 0)
        for variant in spec["states"][:2]:
            variant["transitions"] = [dict(event="retry", action="다시 요청", to=variant["id"])]
        self.assertEqual(run().returncode, 0)
        app["screen_id"] = "other"
        self.assertNotEqual(run().returncode, 0)

    def test_orca_accepts_only_previously_registered_legacy_boards(self):
        folder = self.root.parent / "legacy-ui"
        folder.mkdir()
        (self.app / "view.html").write_text("<p>기존 제품</p>")
        (folder / "after.html").write_text("<p>변경</p>")
        state = dict(id="done", title="완료", description="결과", trigger="저장", kind="new",
                     viewport=[390,844], after="after.html", regions=[[1,1,20,10]], transitions=[])
        spec = dict(source_files=["view.html"], capture_evidence="기존 캡처", states=[state])
        args = ["ui-import", "--source", str(self.app), "--directory", str(folder), "--run-id", "legacy"]
        for platform_scope in (False, True):
            if platform_scope:
                spec["platform_scope"] = {k: dict(applies=k=="mobile-web", source="view.html", reason="기존 기준")
                                          for k in ("mobile-web", "desktop-web", "app")}
                state.update(platform="mobile-web", logical_state="done")
            manifest = folder / "screens.json"
            manifest.write_text(json.dumps(spec))
            self.assertNotEqual(self.call(*args, check=False).returncode, 0)
            legacy = subprocess.check_output([
                sys.executable, "-c",
                "from ui_review import render; from pathlib import Path; import sys; "
                "print(render(Path(sys.argv[1]), Path(sys.argv[2]))['revision'])",
                str(folder), str(self.app)], cwd=PLUGIN / "scripts", text=True).strip()
            with sqlite3.connect(self.root / ".blue-harness/runtime/workflows.sqlite3") as db:
                db.execute("INSERT INTO ui_reviews VALUES(?,?,?,?,?)",
                           ("orca:legacy", legacy, legacy, "old.html", "검토 대기"))
            restored = json.loads(self.call(*args).stdout)
            self.assertEqual(restored["revision"], legacy)
            self.assertNotEqual(self.call(*args[:-1], "another-run", check=False).returncode, 0)
            manifest.write_text(json.dumps(dict(spec, capture_evidence="updated")))
            self.assertNotEqual(self.call(*args, check=False).returncode, 0)

    def test_orca_delta_checks_both_ends_and_rejects_missing_checks(self):
        folder = self.root.parent / "preview"
        folder.mkdir()
        source = self.app / "view.html"
        source.write_text("<p>source</p>")
        spec = dict(source_files=["view.html"], capture_evidence="fixture", states=[])
        for key, target in [("list", "edit"), ("edit", "done"), ("done", ""), ("other", "")]:
            (folder / (key+".html")).write_text("<p>"+key+"</p>")
            spec["states"].append(dict(id=key, title=key, description=key, trigger="open", kind="new",
                                       viewport=[360, 720], after=key+".html", regions=[[1,1,20,10]],
                                       transitions=[dict(to=target, action="open")] if target else []))
        surface_matrix(spec)
        manifest = folder / "screens.json"
        manifest.write_text(json.dumps(spec))
        args = ["ui-import", "--source", str(self.app), "--directory", str(folder), "--run-id", "delta"]
        first = json.loads(self.call(*args).stdout)
        self.assertEqual(first["review_scope"]["mode"], "full")
        guide = json.loads(self.call("brief", "ui-review", "--step", "ui-design-review", "--project", "app").stdout)
        report = dict(status="rework", validation=dict(revision=first["revision"],
                      guide_revision=guide["style_guide"]["revision"], checks={s["id"]: "observed" for s in spec["states"]},
                      comparisons=[dict(service="GOV.UK", source="https://design-system.service.gov.uk/", observation="layout")],
                      findings=[dict(state="edit", problem="spacing", fix="align")]))
        report["validation"]["layout"] = {key:dict(verdict="ok",hierarchy="확인 버튼", geometry="360px", interaction="재시도")
                                          for key in report["validation"]["checks"]}
        path = folder / "review.json"
        path.write_text(json.dumps(report))
        self.call(*args, "--validation-file", str(path))
        (folder / "edit.html").write_text("<p>edited</p>")
        second = json.loads(self.call(*args).stdout)
        required = [prefix + name for prefix in ("", "pc-", "app-") for name in ("list", "edit", "done")]
        self.assertEqual(second["review_scope"]["required"], required)
        report.update(status="ok")
        report["validation"].update(revision=second["revision"], findings=[], checks={"edit":"fixed"})
        path.write_text(json.dumps(report))
        self.assertNotEqual(self.call(*args, "--validation-file", str(path), check=False).returncode, 0)
        report["validation"]["checks"].update(dict.fromkeys(required, "verified"))
        report["validation"]["layout"] = {key: report["validation"]["layout"][key] for key in required}
        report["validation"]["layout"]["edit"]["verdict"] = "rework"
        path.write_text(json.dumps(report))
        self.assertNotEqual(self.call(*args, "--validation-file", str(path), check=False).returncode, 0)
        report["validation"]["layout"]["edit"]["verdict"] = "ok"
        path.write_text(json.dumps(report))
        self.call(*args, "--validation-file", str(path), "--approved-revision", second["revision"])
        rows = json.loads(self.call("ui-reviews").stdout)
        self.assertEqual(rows[0]["validation"]["scope"]["inherited"], ["other", "pc-other", "app-other"])
        source.write_text("<p>new global source</p>")
        self.assertEqual(json.loads(self.call(*args).stdout)["review_scope"]["mode"], "full")
        spec["states"][0]["transitions"][0]["to"] = "missing"
        manifest.write_text(json.dumps(spec))
        self.assertNotEqual(self.call(*args, check=False).returncode, 0)

    def test_ui_comparison_approval_revision_and_optional_team_sync(self):
        self.app.joinpath("view.html").write_text('<!doctype html><link rel="stylesheet" href="view.css"><p>입력</p>')
        self.app.joinpath("view.css").write_text("p{color:blue}")
        team = self.docs / "시안.md"
        team.write_text("기존 팀 시안")
        state = dict(id="form", title="입력", description="필수값 추가", trigger="폼 열기", kind="existing",
                     viewport=[390,844], before="before.html", after="after.html", regions=[[10,20,30,10]],
                     transitions=[dict(action="빈 값 제출", to="error")])
        spec = dict(source_files=["view.html"], capture_evidence="실제 폼의 정적 HTML", design_targets=["product/시안.md"],
                    design_scope={"product/시안.md": dict(anchor="기존 팀 시안", change="오류 문구 변경")},
                    states=[state, dict(state, id="error", title="입력 오류", transitions=[]),
                            dict(state, id="unrelated", title="별도 화면", transitions=[])])
        self.responses(answer(flags=dict(implementation_design=False,implementation_plan=False,ui_review=True)),
                       answer(preview=spec), answer("rework", check_ui=True), answer(preview=spec), answer(check_ui=True))
        res = json.loads(self.call("start", "implementation", "--project", "app", "--task", "필수값 추가",
                                   "--issue-url", "https://github.com/demo/app/issues/12").stdout)
        rid = res["id"]
        first = res["ui_preview"]
        self.assertEqual(first["validation"]["scope"]["required"], ["form", "error", "pc-form", "pc-error", "app-form", "app-error"])
        self.assertEqual(first["validation"]["scope"]["inherited"], ["unrelated", "pc-unrelated", "app-unrelated"])
        self.assertIn("unrelated", first["validation"]["checks"])
        pending = json.loads(self.call("continue-issue","https://github.com/demo/app/issues/12").stdout)
        self.assertEqual((pending["id"], pending["request_id"], pending["next_action"]),
                         (rid, res["request_id"], "answer_question"))
        self.assertIn("ui-approval", res["current"]["step"])
        board = Path(first["path"]).read_text()
        for value in ("소스 HTML 렌더링", "빈 값 제출", "입력 오류", 'href="#error"', "p{color:blue}", "github.com/demo/app/issues/12"):
            self.assertIn(value, board)
        self.assertEqual(team.read_text(), "기존 팀 시안")
        self.responses(answer(preview=dict(spec, capture_evidence="수정의견 반영")), answer(check_ui=True))
        revised = json.loads(self.call("resume", rid, "--revise", "--request-id", res["request_id"], "--answer", "오류 문구 수정").stdout)
        self.assertNotEqual(first["path"], revised["ui_preview"]["path"])
        self.assertNotEqual(self.call("resume", rid, "--approve", "--request-id", res["request_id"], "--answer", "승인", check=False).returncode, 0)
        gate = json.loads(self.call("resume", rid, "--approve", "--request-id", revised["request_id"], "--answer", "승인").stdout)
        self.assertIn("product/시안.md", gate["approval_request"])
        self.assertEqual(team.read_text(), "기존 팀 시안")
        master = json.loads(self.call("design-master").stdout)
        self.assertTrue(Path(master["path"]).is_file())
        if not master["pending"]:
            self.assertTrue(master["screens"])
            self.assertEqual(master["screens"][0]["history"][0]["issue"], "demo/app#12")
            self.assertEqual(master["screens"][0]["history"][0]["run"], rid)
        self.responses(answer(sync_file="product/시안.md"), answer(), answer(), answer(evidence=["상태 검증"]))
        end = json.loads(self.call("resume", rid, "--approve", "--request-id", gate["request_id"], "--answer", "반영").stdout)
        self.assertEqual(end["state"], "completed", end)
        self.assertEqual(team.read_text(), "기존 팀 시안")
        entries = json.loads(self.call("design-inbox").stdout)
        self.assertEqual(entries[0]["status"], "팀 원본 검토 대기")
        self.assertTrue(Path(entries[0]["proposal"]["path"]).is_file())
        from urllib.parse import urlencode
        from urllib.request import urlopen
        dashboard = subprocess.Popen([sys.executable, str(CLI), "dashboard", "--workspace", str(self.root), "--port", "0"],
                                     stdout=subprocess.PIPE, text=True)
        try:
            url = dashboard.stdout.readline().split(" · ")[1].strip().rstrip("/")
            with urlopen(url + "/ui-reviews?q=12", timeout=5) as resp:
                page = resp.read().decode()
            self.assertIn("팀 시안 반영 이력", page)
            self.assertIn("원본과 제안 비교", page)
            params = urlencode(dict(id=rid, revision=entries[0]["revision"]))
            with urlopen(url + "/team-preview?" + params, timeout=5) as resp:
                self.assertEqual(resp.read(), Path(entries[0]["proposal"]["path"]).read_bytes())
        finally:
            dashboard.terminate()
            dashboard.wait(timeout=5)
            dashboard.stdout.close()
        follow = ["start", "implementation", "--project", "app", "--task", "승인된 폼 구현",
                  "--design-run", rid, "--design-revision", revised["ui_preview"]["revision"]]
        self.responses(answer(flags=dict(implementation_design=False,implementation_plan=False,ui_review=True)),
                       answer(), answer(), answer(evidence=["폼 상태 검사"]))
        linked = json.loads(self.call(*follow).stdout)
        self.assertEqual((linked["state"], linked["design_basis"]["run"]), ("completed", rid))
        self.app.joinpath("view.css").write_text("p{color:red}")
        self.assertNotEqual(self.call(*follow, check=False).returncode, 0)
        self.app.joinpath("view.css").write_text("p{color:blue}")
        retrospective = Path(end["retrospective_path"]).read_text()
        for note in ("오류 상태에서 버튼과 겹침", "오류 문구 수정"):
            self.assertIn(note, retrospective)
        self.assertNotIn("건너뛰기로", retrospective)

        rows = json.loads(self.call("ui-reviews", "--issue", "demo/app#12").stdout)
        self.assertEqual([r["status"] for r in rows], ["승인", "수정 요청", "검증 수정 요청"])
        self.assertTrue(all(Path(r["path"]).is_file() for r in rows))
        self.assertEqual(json.loads(self.call("ui-reviews", "--issue", "2").stdout), [])
        developer = [json.loads(line)[2] for line in self.trace.read_text().splitlines()
                     if "확정된 작업만 구현" in json.loads(line)[2]["step"]][0]
        self.assertEqual(developer["approved_ui"]["revision"], revised["ui_preview"]["revision"])
        self.assertEqual(developer["style_guide"]["revision"], developer["approved_ui"]["validation"]["guide_revision"])
        self.assertTrue(developer["approved_ui"]["reviewer"])

        for targets in ([], ["product/시안.md"]):
            self.responses(answer(preview=dict(spec, design_targets=targets)), answer(check_ui=True))
            start = json.loads(self.call("start", "ui-review", "--task", "시안", "--project", "app").stdout)
            self.app.joinpath("view.css").write_text("p{color:red}")
            approval = ["resume", start["id"], "--approve", "--request-id", start["request_id"], "--answer", "승인"]
            self.assertNotEqual(self.call(*approval, check=False).returncode, 0)
            self.app.joinpath("view.css").write_text("p{color:blue}")
            approved = json.loads(self.call(*approval).stdout)
            if targets:
                self.assertEqual(approved["current"]["step"], "ui-sync-choice")
                approved = json.loads(self.call("resume", start["id"], "--approve", "--request-id",
                                      approved["request_id"], "--answer", "건너뛰기").stdout)
            self.assertEqual(approved["state"], "completed")
            self.assertEqual(team.read_text(), "기존 팀 시안")
        entries = json.loads(self.call("design-inbox").stdout)
        self.assertEqual(entries[0]["status"], "반영 보류")

    def test_missing_team_element_keeps_issue_design_change_after_implementation(self):
        (self.app/"view.html").write_text("<button id='pay'>결제</button>")
        (self.docs/"시안.md").write_text("장바구니")
        name = "product/시안.md"
        state = dict(id="pay", title="결제", description="파란 버튼", trigger="결제 확인", kind="existing",
                     viewport=[390,844], before="before.html", after="after.html", regions=[[5,5,10,10]], transitions=[])
        spec = dict(source_files=["view.html"], capture_evidence="현재 결제 버튼", states=[state], design_targets=[name],
                    design_scope={name:dict(anchor="결제 버튼", change="버튼을 파란색으로 변경", prerequisite="버튼 추가", prior_issue="#10")})
        self.responses(answer(flags=dict(implementation_design=False,implementation_plan=False,ui_review=True)),
                       answer(preview=spec), answer(check_ui=True))
        pending = json.loads(self.call("start","implementation","--project","app","--task","버튼 색 변경").stdout)
        self.responses(answer(), answer(), answer(evidence=["파란 버튼 검증"]))
        end = json.loads(self.call("resume",pending["id"],"--approve","--request-id",pending["request_id"],"--answer","승인").stdout)
        self.assertEqual(end["state"], "completed")
        row, = json.loads(self.call("design-followups").stdout)
        self.assertEqual((row["status"],row["prior_issue"]), ("선행 시안 대기","#10"))
        (self.docs/"시안.md").write_text("장바구니와 결제 버튼")
        ready, = json.loads(self.call("design-followups").stdout)
        self.assertEqual(ready["status"], "내 변경 반영 가능")
        self.assertEqual(ready["change"], "버튼을 파란색으로 변경")
        from urllib.request import urlopen
        server = subprocess.Popen([sys.executable, str(CLI), "dashboard", "--workspace", str(self.root), "--port", "0"],
                                  stdout=subprocess.PIPE, text=True)
        try:
            base = server.stdout.readline().split(" · ")[1].strip().rstrip("/")
            with urlopen(base + "/ui-reviews",timeout=5) as resp:
                page = resp.read().decode()
            for label in ("아직 팀 시안에 반영할 내 변경", "내 변경 반영 가능", "#10", "버튼을 파란색으로 변경"):
                self.assertIn(label, page)
        finally:
            server.terminate()
            server.wait(timeout=5)
            server.stdout.close()

    def test_visual_change_uses_project_rule_and_requires_real_qa_capture(self):
        (self.app / "view.html").write_text("<button>닫기</button>")
        policy = dict(preapproved_rules={"copy":"기존 동작의 문구 수정"})
        (self.app / ".blue-harness.json").write_text(json.dumps(dict(ui_review=policy)))
        change = dict(level="visual", reason="문구만 변경", screens=["reader"], checks=["닫기"], files=["view.html"], rule_id="copy")
        flags = dict(implementation_plan=False, implementation_design=False, ui_review=True)
        self.responses(answer(flags=flags, ui_change=change), answer(), answer(), answer(evidence=["QA 완료"]))
        state = json.loads(self.call("start", "implementation", "--project", "app", "--task", "닫기 문구 수정").stdout)
        self.assertEqual((state["state"], state["current"]["step"]), ("waiting", "qa"))
        steps = [json.loads(line)[2]["step"] for line in self.trace.read_text().splitlines()]
        self.assertFalse(any("격리된 복사본" in step for step in steps))
        self.assertIn("visual-evidence.json", state["reason"])
        change["rule_id"] = "unknown"
        self.responses(answer(flags=flags, ui_change=change), answer("blocked", summary="원본 캡처 대기"))
        state = json.loads(self.call("start", "implementation", "--project", "app", "--task", "버튼 검토").stdout)
        self.assertEqual((state["current"]["step"], state["ui_change"]["level"]), ("ui-preview", "interaction"))

    def test_existing_ux_pattern_uses_default_storyboard_skip_and_requires_qa(self):
        (self.app / "view.html").write_text("<button>닫기</button>")
        change = dict(level="visual", reason="기존 버튼 스타일 토큰 적용, 화면 이동 그대로",
                      screens=["reader"], checks=["닫기 동작"], files=["view.html"], rule_id="existing-ux-pattern")
        flags = dict(implementation_plan=False, implementation_design=False, ui_review=True)
        self.responses(answer(flags=flags, ui_change=change), answer(), answer(), answer(evidence=["QA 완료"]))
        state = json.loads(self.call("start", "implementation", "--project", "app", "--task", "기존 버튼 간격 수정").stdout)
        self.assertEqual((state["state"], state["current"]["step"]), ("waiting", "qa"))
        self.assertIn("visual-evidence.json", state["reason"])
        self.assertFalse(any("격리된 복사본" in json.loads(line)[2]["step"]
                             for line in self.trace.read_text().splitlines()))

    def test_approved_rework_limit_returns_to_implementation(self):
        self.responses(answer(), *[item for _ in range(4) for item in (answer(), answer("rework", summary="수정 필요"))])
        waiting = json.loads(self.call("start", "implementation", "--project", "app", "--task", "재작업 한도").stdout)
        self.assertEqual(waiting["state"], "waiting")
        self.assertTrue(waiting["approval"])
        self.call("question-shown", waiting["id"], "--request-id", waiting["request_id"])
        self.responses(answer(), answer(), answer(evidence=["QA 완료"]))
        finished = json.loads(self.call("resume", waiting["id"], "--request-id", waiting["request_id"],
                                       "--approve", "--answer", "수정 재개").stdout)
        self.assertEqual(finished["state"], "completed")
        steps = [json.loads(line)[2]["step"] for line in self.trace.read_text().splitlines()]
        self.assertIn("확정된 작업만 구현", steps[-3])

    def test_approval_visible_only_after_delivery(self):
        self.responses(answer("decision", question="누가 수정합니까?", options=["대표", "모두"]))
        command = self.call("start", "implementation", "--project", "app", "--task", "수정 권한")
        result = json.loads(command.stdout)
        key = result["id"]
        self.assertIn("A. 대표", result["approval_request"])
        self.assertIn("질문 전달 대기", self.call("journal", key).stdout)
        self.assertNotEqual(self.call("question-shown", key, "--request-id", "stale", check=False).returncode, 0)
        self.call("question-shown", key, "--request-id", result["request_id"])
        self.assertIn("사람 승인 요청", self.call("journal", key).stdout)
        self.assertNotEqual(self.call("resume", key, "--answer", "대표", check=False).returncode, 0)

    def test_bug_comparison_requires_current_tool_observations_and_archives_html(self):
        from urllib.request import urlopen
        (self.app / "check.py").write_text('from pathlib import Path\nprint(Path("version.txt").read_text())')
        (self.app / "version.txt").write_text("500")
        self.responses(answer(evidence=["해결됨"]))
        started = json.loads(self.call("start", "bug-fix", "--task", "빈 입력 버그", "--project", "app").stdout)
        self.assertEqual(started["state"], "waiting")
        key = started["id"]
        self.responses(answer(inspect=True), answer(), answer(repair="400"), answer(), answer(inspect=True, claim="200"))
        wait = json.loads(self.call("resume", key, "--answer", "검사 실행").stdout)
        self.assertEqual(wait["state"], "waiting")
        self.assertIn("출력", wait["reason"])
        self.responses(answer(inspect=True))
        self.assertEqual(json.loads(self.call("resume", key, "--answer", "실제 출력 대조").stdout)["state"], "completed")
        with sqlite3.connect(self.root / ".blue-harness/runtime/workflows.sqlite3") as db:
            data = json.loads(db.execute("SELECT data FROM runs WHERE id=?", (key,)).fetchone()[0])
        qa = data["history"][-1]
        self.assertNotIn("comparison", qa)
        self.assertNotIn("evidence", qa)
        doc = self.root / ".blue-harness/runtime/reports" / (qa["document"] + ".html")
        before_after = json.loads(self.call("evidence", key, "--entry", str(len(data["history"])), "--field", "comparison").stdout)
        self.assertEqual(before_after["before"]["empty"]["actual"], "500")
        self.assertEqual(before_after["after"]["empty"]["actual"], "400")
        self.assertNotEqual(before_after["before"]["empty"]["sha256"], before_after["after"]["empty"]["sha256"])
        server = subprocess.Popen([sys.executable, str(CLI), "dashboard", "--workspace", str(self.root), "--port", "0"],
                                  stdout=subprocess.PIPE, text=True)
        try:
            url = server.stdout.readline().split(" · ")[1]
            for path, expected in [("reports", qa["document"]), ("run?id="+key, qa["document"]),
                                   ("report?id="+qa["document"], "500</td><td>400")]:
                with urlopen(url+path) as response:
                    self.assertIn(expected, response.read().decode())
        finally:
            server.terminate()
            server.wait()
            server.stdout.close()
        self.assertTrue(doc.is_file())

    def test_archive_old_reports_is_idempotent_and_keeps_existing_evidence(self):
        self.call("notify", "off")
        key = "previous"
        old = dict(id=key, task="이전 작업", steps=[], flags={}, state="completed", workflow="implementation",
                   history=[dict(step="qa",worker="oldworker",status="ok",summary="검증",evidence=["old-output"])])
        dbpath = self.root / ".blue-harness/runtime/workflows.sqlite3"
        with sqlite3.connect(dbpath) as db:
            db.execute("INSERT INTO runs VALUES (?,?)",(key, json.dumps(old)))
        for count in (1,0):
            self.assertEqual(json.loads(self.call("archive-reports").stdout)["converted_runs"],count)
        with sqlite3.connect(dbpath) as db:
            doc, = db.execute("SELECT id FROM reports WHERE run=?", (key,)).fetchone()
            self.assertNotIn("old-output", db.execute("SELECT data FROM runs WHERE id=?", (key,)).fetchone()[0])
        self.assertEqual(json.loads(self.call("evidence",key,"--entry","1","--field","evidence").stdout), ["old-output"])
        (dbpath.parent / "reports" / (doc+".html")).write_text("modified")
        self.assertNotEqual(self.call("evidence",key,"--entry","1",check=False).returncode,0)

    def test_orca_comparison_uses_dispatch_traces_and_requires_matching_input(self):
        trace = self.root.parent/"dispatch.jsonl"
        def record(step, actual, fixture):
            command = "python3 check.py"
            result = answer(comparisons=[dict(case="empty",input=fixture,environment="linux",expected="400",
                                              actual=actual,command=command)])
            events = [dict(type="item.completed",item=dict(type="command_execution",command=command,
                          aggregated_output=actual,exit_code=0)),dict(type="item.completed",item=dict(
                          type="agent_message",text=json.dumps(result)))]
            trace.write_text("\n".join(json.dumps(e) for e in events))
            return self.call("announce","bug-fix","--step",step,"--event","completed","--run-id","R1",
                             "--dispatch",step+"-worker","--runtime","codex","--trace-file",str(trace),check=False)
        self.call("orca-run","R1","--event","started","--task","테스트")
        self.assertEqual(record("reproduce","500","input1").returncode,0)
        self.assertNotEqual(self.call("orca-run","R1","--event","completed","--task","테스트",check=False).returncode,0)
        self.assertNotEqual(record("qa","400","different-input").returncode,0)
        self.assertEqual(record("qa","400","input1").returncode,0)
        self.call("orca-run","R1","--event","completed","--task","테스트")

    def test_label_limits_role_and_skips_server_design(self):
        self.env["GH_ISSUE_FIXTURE"] = json.dumps({"labels":[{"name":"FE"}]})
        self.responses(answer(flags=dict(implementation_design=True,implementation_plan=False,ui_review=False),
                              implementation_roles=["frontend","backend"]), answer(plan=[dict(task="web",verify="check")]),
                       answer(), answer(), answer(evidence=["web test"]))
        res = json.loads(self.call("start","implementation","--project","app","--task","담당 작업",
                                   "--issue-url","https://github.com/demo/app/issues/10").stdout)
        self.assertEqual(res["implementation_roles"], ["frontend"])
        state = json.loads(self.call("status", res["id"]).stdout)
        self.assertNotIn("implementation-design", [h["step"] for h in state["history"]])
        self.assertIn("웹 프론트엔드", self.call("watch", res["id"]).stdout)

    def test_concurrent_roles_across_ui_approval_and_join(self):
        import time
        marks = self.root.parent / "markers"
        marks.mkdir()
        self.env["PARALLEL_MARKERS"] = str(marks)
        roles = ["backend","frontend","app"]
        self.env["GH_ISSUE_FIXTURE"] = json.dumps({"labels":[{"name":"fe"}]})
        (self.app/"view.html").write_text("<html><p>form</p></html>")
        spec = dict(source_files=["view.html"], capture_evidence="실제 폼의 정적 HTML",design_targets=[],
                    states=[dict(id="form",title="Form",description="change",trigger="open",kind="existing",
                       viewport=[390,844],before="before.html",after="after.html",regions=[[10,20,30,10]],transitions=[])])
        tasks = [dict(role=r, task=r, verify="verify", files=[r+".txt"], independent=True) for r in roles]
        self.responses(answer(implementation_roles=roles,flags=dict(implementation_plan=True,implementation_design=True,ui_review=True)),
                       answer(parallel_plan=dict(contract="GET /v1 -> id",tasks=tasks)),
                       answer(preview=spec), answer(check_ui=True))
        res = json.loads(self.call("start","implementation","--project","app","--role","all","--task","풀스택",
                                   "--issue-url","https://github.com/demo/app/issues/10").stdout)
        self.assertEqual(res["current"]["step"],"ui-approval",res)
        deadline = time.monotonic()+5
        while not (marks/"backend").exists() and time.monotonic()<deadline:
            time.sleep(.05)
        self.assertEqual([p.name for p in marks.iterdir()],["backend"])
        self.assertFalse((self.app/"backend.txt").exists())
        self.responses(answer(plan=[dict(task="join",verify="run")]),answer(),answer(evidence=["통합 테스트"]))
        done = json.loads(self.call("resume",res["id"],"--approve","--request-id",res["request_id"],"--answer","승인").stdout)
        self.assertEqual(done["state"],"completed",done)
        for role in roles:
            self.assertEqual((self.app/(role+".txt")).read_text(), role)

    def test_independent_tasks_with_the_same_role_join_before_review(self):
        marks = self.root.parent / "parallel-fe"
        marks.mkdir()
        self.env.update(PARALLEL_MARKERS=str(marks), PARALLEL_TASK_NAMES="filter,download")
        tasks = [dict(role="frontend", task=name, verify=name + " test",
                      files=[name + ".txt"], independent=True) for name in ("filter", "download")]
        self.responses(answer(implementation_roles=["frontend"], parallel_plan=dict(contract="사용자 목록 조회", tasks=tasks),
                              flags=dict(implementation_design=False, implementation_plan=False, ui_review=False)),
                       answer(), answer(evidence=["통합 검사"]))
        run = json.loads(self.call("start", "implementation", "--project", "app",
                                   "--role", "frontend", "--task", "사용자 목록 기능 구현").stdout)
        self.assertEqual(run["state"], "completed", run)
        job_files = (self.root / ".blue-harness/runtime/parallel" / run["id"]).glob("*/job.json")
        jobs = [json.loads(path.read_text())["worker"] for path in job_files]
        self.assertEqual({job["step"] for job in jobs}, {"implement-frontend", "implement-frontend-2"})
        self.assertTrue(all(job["role"] == "frontend" for job in jobs))
        for task in tasks:
            self.assertEqual((self.app / task["files"][0]).read_text(), "frontend")
        self.assertTrue(all((marks / name).exists() for name in ("filter", "download")))

    def test_parallel_blocked_lane_returns_before_slow_lane_and_resumes(self):
        marks = self.root.parent / "parallel-control"
        marks.mkdir()
        self.env.update(PARALLEL_MARKERS=str(marks), PARALLEL_TASK_NAMES="slow,ask", PARALLEL_WAIT_FOR_ANSWER="1")
        tasks = [dict(role="backend", task=name, verify=name, files=[name + ".txt"], independent=True)
                 for name in ("slow", "ask")]
        self.responses(answer(implementation_roles=["backend"], parallel_plan=dict(contract="확정된 API", tasks=tasks),
                              flags=dict(implementation_design=False, implementation_plan=False, ui_review=False)))
        try:
            run = json.loads(self.call("start", "implementation", "--project", "app", "--role", "backend", "--task", "백엔드 기능").stdout)
            self.assertEqual(run["state"], "waiting", run)
            self.assertIn("다운로드 형식", run["reason"])
            self.assertFalse((self.app / "slow.txt").exists())
        finally:
            (marks / "release").touch()
        self.responses(answer(), answer(evidence=["통합 확인"]))
        finished = json.loads(self.call("resume", run["id"], "--answer", "CSV").stdout)
        self.assertEqual(finished["state"], "completed", finished)
        calls = [json.loads(line)[2]["task"] for line in self.trace.read_text().splitlines()]
        self.assertEqual((calls.count("slow"), calls.count("ask")), (1, 2))

    def test_resume_same_issue_after_orphan_worker_exits(self):
        import time
        issue = "https://github.com/demo/app/issues/23"
        marker = self.root.parent/"stage"
        self.env["PAUSE_IMPL"] = str(marker)
        self.responses(answer(),answer())
        initial = subprocess.Popen([sys.executable,str(CLI),"workflow","start","implementation","--project","app",
                                    "--issue-url",issue,"--task","구현"],cwd=self.root, env=self.env,
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            until = time.monotonic()+8
            while not marker.exists() and time.monotonic()<until:
                time.sleep(.05)
            self.assertTrue(marker.exists())
            key = json.loads(self.call("issue-context",issue).stdout)["active"][0]["id"]
            initial.kill()
            initial.wait(timeout=3)
            again = json.loads(self.call("start","implementation","--issue-url",issue,"--task","계속").stdout)
            self.assertEqual((again["id"],again["next_action"]), (key,"watch"))
            self.assertEqual(json.loads(self.call("issue-context",issue.replace("/app/", "/other/")).stdout)["active"],[])
            marker.with_suffix(".release").touch()
            until = time.monotonic()+5
            while time.monotonic()<until:
                info = json.loads(self.call("issue-context",issue).stdout)
                if info["next_action"] == "resume_checkpoint":
                    break
            self.assertEqual(info["next_action"],"resume_checkpoint")
            self.responses(answer(),answer(),answer(evidence=["검증"]))
            done = json.loads(self.call("continue-issue",issue).stdout)
            self.assertEqual((done["id"],done["state"],done["resumed_from"]), (key,"completed","implement"))
            self.assertEqual(len(json.loads(self.call("status").stdout)),1)
            history = json.loads(self.call("status",key).stdout)["history"]
            self.assertEqual([v["step"] for v in history].count("preflight"),1)
        finally:
            marker.with_suffix(".release").touch()
            if initial.poll() is None:
                initial.kill()
                initial.wait()

    def test_issue_attach_across_orca_and_local_keeps_gates(self):
        issue = "https://github.com/demo/app/issues/24"
        self.responses(answer("decision",question="범위 선택?"))
        local = json.loads(self.call("start","implementation","--project","app","--issue-url",issue,"--task","구현").stdout)
        cmd = ("orca-run","R24","--event","started","--task","구현","--issue-url",issue)
        found = json.loads(self.call(*cmd).stdout)
        self.assertEqual(found["active"][0]["request_id"],local["request_id"])
        self.assertEqual(found["active"][0]["id"],local["id"])
        self.call("cancel",local["id"],"--reason","취소")
        self.call(*cmd)
        found = json.loads(self.call("start","auto","--issue-url",issue,"--task","다른 터미널").stdout)
        self.assertEqual((found["orca_run"],found["next_action"]),("R24","bind_orca"))
        self.call("orca-run","R25","--event","started","--issue-url",issue,"--task","별도 영역","--separate-run")
        self.assertEqual(json.loads(self.call("continue-issue",issue).stdout)["next_action"],"choose_run")
        self.assertEqual(json.loads(self.call("continue-issue",issue,"--run-id","orca:R25").stdout)["orca_run"],"R25")

    def test_retrospective_closes_feedback_loop_without_crossing_project_or_role(self):
        lesson = dict(symptom="오류 안내 겹침",cause="고정 높이",evidence="360px 폼 재현",prevention="360px 오류 상태 확인")
        self.responses(answer(),answer(),answer(),answer(evidence=["OK"]))
        run = json.loads(self.call("start","implementation","--project","app","--role","frontend","--task","오류 안내").stdout)["id"]
        note = json.loads(self.call("feedback",run,"--role","frontend","--note","오류가 가려짐").stdout)
        def brief(role, project="app"):
            return json.loads(self.call("brief","implementation","--step","implement","--role",role,"--project",project).stdout)
        self.assertEqual(brief("frontend")["feedback_to_check"][0]["id"],note["feedback_id"])
        self.assertNotIn("feedback_to_check",brief("app"))
        self.assertNotIn("feedback_to_check",brief("frontend","product"))
        self.responses(answer(),answer(antipatterns=[dict(lesson,feedback_id=note["feedback_id"])]),
                       answer(),answer(evidence=["OK"]))
        self.call("start","implementation","--project","app","--role","frontend","--task","오류 검증")
        key = json.loads(self.call("knowledge","list","--project","app").stdout)[0]["id"]
        self.call("knowledge","accept",key,"--project","app")
        self.assertNotIn("feedback_to_check",brief("frontend"))
        self.assertNotIn("verified_antipatterns",brief("backend"))
        self.assertEqual(brief("frontend")["verified_antipatterns"][0]["id"],key)
        self.responses(answer(),answer(antipatterns=[lesson],lesson_checks=[dict(id=key,outcome="recurred",evidence="320px에서 재발")]),
                       answer(),answer(evidence=["재검증"]))
        done = json.loads(self.call("start","implementation","--project","app","--role","frontend","--task","경계 확인").stdout)
        self.assertIn("320px에서 재발",Path(done["retrospective_path"]).read_text())
        lessons = json.loads(self.call("knowledge","list","--project","app").stdout)
        self.assertEqual([(v["id"],v["status"]) for v in lessons], [(key,"accepted")])

    def test_feature_technical_bug_and_recovery(self):
        for name, responses in (
            ("feature-request", [answer(flags={"design": False, "plan": True}), *[answer() for _ in range(4)]]),
            ("technical-change", [answer() for _ in range(4)]),
            ("recovery", [answer(), answer()]),
        ):
            with self.subTest(name=name):
                self.responses(*responses)
                result = json.loads(self.call("start", name, "--project", "app", "--task", "점검").stdout)
                self.assertEqual(result["state"], "completed")
                self.assertEqual(json.loads(self.queue.read_text()), [])

    def issue_fixture(self):
        directory = self.app / ".blue-harness"
        directory.mkdir()
        (self.app / "ticket.md").write_text("## 재현\n{{steps}}\n\n## 완료\n{{acceptance}}")
        cfg = {"repository": "example/mobile", "title": "[{{kind}}] {{title}}",
               "instructions": ["재현 절차는 번호 목록으로 쓴다."],
               "body_template": "ticket.md", "labels": ["team:app", "type:{{kind}}"]}
        (directory / "issues.json").write_text(json.dumps(cfg))
        self.remote = self.trace.parent / "remote.json"
        stub = self.trace.parent / "gh"
        stub.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[:3] == ["api", "--hostname", "github.com"]
endpoint = args[3]
remote = Path(os.environ["GH_FIXTURE"])
if "--method" in args:
    assert args[args.index("--method")+1] == "POST"
    assert args[args.index("--input")+1] == "-"
    assert endpoint == "repos/example/mobile/issues"
    if remote.exists():
        sys.exit("duplicate POST")
    payload = json.load(sys.stdin)
    issue = {**payload, "labels": [{"name": n} for n in payload["labels"]], "number": 37,
             "html_url":"https://github.com/example/mobile/issues/37"}
    remote.write_text(json.dumps(issue))
    if os.environ.get("GH_LOST"):
        sys.exit("connection reset after request")
    print(json.dumps(issue))
elif "--paginate" in args:
    assert "state=all" in endpoint and "--jq" in args
    if remote.exists():
        issue = json.loads(remote.read_text())
        assert issue["body"].splitlines()[-1] in args[-1]
        print(json.dumps(issue))
else:
    assert endpoint.startswith("repos/example/mobile")
    print("example/mobile" if endpoint == "repos/example/mobile" else "{}")
""")
        stub.chmod(0o755)
        self.env["GH_FIXTURE"] = str(self.remote)
        return {"kind": "bug", "title": "설정 복구", "steps": "앱 재시작", "acceptance": "꺼짐 유지"}

    def test_standalone_issue_and_orca_reuse(self):
        fields = self.issue_fixture()
        self.responses(answer(fields=fields))
        result = json.loads(self.call("start", "issue-create", "--project", "app", "--task", "이슈 생성").stdout)
        self.assertEqual(result["issue"], {"repository": "example/mobile", "number": 37,
                                          "url": "https://github.com/example/mobile/issues/37"})
        remote = json.loads(self.remote.read_text())
        self.assertEqual(remote["title"], "[bug] 설정 복구")
        self.assertEqual(remote["body"].split("\n\n<!--")[0], "## 재현\n앱 재시작\n\n## 완료\n꺼짐 유지")
        self.assertEqual([v["name"] for v in remote["labels"]], ["team:app", "type:bug"])
        state = json.loads(self.call("status", result["id"]).stdout)
        self.assertEqual(state["history"][-1]["issue"], result["issue"])
        # A separate Orca request uses the same coordinator action and caches its own receipt.
        self.remote.unlink()
        brief = json.loads(self.call("brief", "policy-change", "--step", "issue-publish",
                                     "--topic", "환불", "--issue-project", "app").stdout)
        self.assertEqual((brief["action"], brief["issue_project"]), ("github-create", "app"))
        self.assertIn("{{steps}}", brief["issue_format"]["body"])
        rules = ["재현 절차는 번호 목록으로 쓴다."]
        self.assertEqual(brief["issue_format"]["instructions"], rules)
        local_context = json.loads(self.trace.read_text().splitlines()[0])[2]
        self.assertEqual(local_context["issue_format"]["instructions"], rules)
        other_brief = json.loads(self.call("brief", "issue-create", "--step", "issue-draft",
                                           "--project", "product").stdout)
        self.assertNotIn("instructions", other_brief["issue_format"])
        self.assertNotIn(rules[0], remote["body"])
        f = self.trace.parent / "fields.json"
        f.write_text(json.dumps(fields))
        args = ("publish-issue", "--project", "app", "--request-id", "orca-run/task1", "--fields-file", str(f))
        self.assertEqual(json.loads(self.call(*args).stdout), result["issue"])
        self.assertEqual(json.loads(self.call(*args).stdout), result["issue"])
        other = self.call("publish-issue", "--project", "product", "--request-id", "orca-run/task1",
                          "--fields-file", str(f), check=False)
        self.assertNotEqual(other.returncode, 0)

    def test_issue_lost_response_recovers_at_publish(self):
        fields = self.issue_fixture()
        self.env["GH_LOST"] = "yes"
        self.responses(answer(flags={"design": False, "plan": False}), answer(), answer(), answer(),
                       answer(fields=fields))
        failed = json.loads(self.call("start", "policy-change", "--publish-issue", "--topic", "환불",
                                      "--issue-project", "app", "--task", "정책과 후속 이슈", check=False).stdout)
        self.assertEqual((failed["state"], failed["current"]["step"]), ("failed", "issue-publish"))
        self.assertTrue(self.remote.exists())
        result = json.loads(self.call("resume", failed["id"], "--answer", "기존 게시 결과 확인").stdout)
        self.assertEqual((result["state"], result["issue"]["number"]), ("completed", 37))

    def test_unconfirmed_post_and_missing_labels_keep_original_issue(self):
        fields = self.issue_fixture()
        self.env["GH_LOST"] = "yes"
        self.responses(answer(fields=fields))
        failed = json.loads(self.call("start", "issue-create", "--project", "app", "--task", "등록",
                                      check=False).stdout)
        created = json.loads(self.remote.read_text())
        self.remote.unlink()
        unknown = json.loads(self.call("resume", failed["id"], "--answer", "확인", check=False).stdout)
        self.assertIn("--retry-unconfirmed", unknown["reason"])
        self.assertFalse(self.remote.exists())
        labels = created["labels"]
        created["labels"] = []
        self.remote.write_text(json.dumps(created))
        partial = json.loads(self.call("resume", failed["id"], "--answer", "재조회", check=False).stdout)
        self.assertIn("https://github.com/example/mobile/issues/37", partial["reason"])
        self.assertIn("team:app", partial["reason"])
        created["labels"] = labels
        self.remote.write_text(json.dumps(created))
        recovered = json.loads(self.call("resume", failed["id"], "--answer", "라벨 확인").stdout)
        self.assertEqual(recovered["issue"]["number"], 37)

    def test_draft_only_and_missing_custom_field(self):
        fields = self.issue_fixture()
        self.responses(*[answer() for _ in range(3)], answer(fields=fields))
        draft = json.loads(self.call("start", "technical-change", "--project", "app", "--task", "초안만").stdout)
        self.assertEqual(draft["state"], "completed")
        self.assertNotIn("issue", draft)
        history = json.loads(self.call("status", draft["id"]).stdout)["history"]
        self.assertEqual(history[-1]["draft"]["labels"], ["team:app", "type:bug"])
        del fields["acceptance"]
        self.responses(answer(fields=fields))
        fail = json.loads(self.call("start", "issue-create", "--project", "app", "--task", "생성", check=False).stdout)
        self.assertIn("acceptance", fail["reason"])
        self.assertFalse(self.remote.exists())


if __name__ == "__main__":
    unittest.main()
