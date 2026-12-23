import json
import importlib.util
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
URL = "https://github.com/demo/project/pull/7"

GH = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
path = Path(os.environ["GH_FIXTURE"])
data = json.loads(path.read_text())
endpoint = sys.argv[4]
if endpoint == "user":
    response = {"id": 19}
elif "--paginate" in sys.argv:
    response = [[entry for entry in data["posts"] if entry["endpoint"] == endpoint]]
elif "-X" in sys.argv:
    method = sys.argv[sys.argv.index("-X")+1]
    entry = json.load(sys.stdin)
    entry.update(user={"id": 19}, id=42, html_url="https://github.com/demo/project/pull/7#receipt")
    if method == "PATCH":
        assert endpoint.endswith("/issues/comments/42")
        data["posts"][0].update(entry)
    else:
        data["posts"].append(dict(endpoint=endpoint, **entry))
    response = entry
elif "-H" in sys.argv:
    print("diff --git a/a.txt b/a.txt\\n@@ -1 +1 @@\\n-old\\n+new")
    sys.exit(0)
else:
    if data.get("move") and data["reads"] >= 2:
        data["head"] = "f" * 40
    data["reads"] += 1
    response = dict(title="결제 흐름 변경", body="PR 인수 조건", state=data.get("state", "open"), base={"sha":data["base"]}, head={"sha":data["head"]})
    if data.get("merged"):
        response.update(merged=True, merge_commit_sha=data["merge_commit_sha"])
path.write_text(json.dumps(data))
print(json.dumps(response))
'''

MODEL = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
prompt = sys.stdin.read()
trace = Path(os.environ["MODEL_TRACE"])
with trace.open("a") as file:
    file.write(Path(sys.argv[0]).name+"\\n")
if "독립 PR 리뷰 워커로서" in prompt:
    assert "+new" in prompt and "위임된 역할 — pr-reviewer" in prompt and ("PR 인수 조건" in prompt or "통합 브랜치 검토" in prompt)
    if os.environ.get("MODEL_EXPECT_DIFF"):
        assert os.environ["MODEL_EXPECT_DIFF"] in prompt
    report = dict(status="rework", summary="경계값 수정 필요", checked="입력 분기", limitations="기기 테스트 미실행", findings=[
        dict(path="a.txt", line=1, side="RIGHT", severity=2, title="경계값 오류", impact="0 입력이 실패", evidence="0 제외", action="0 입력 검사")])
    if os.environ.get("MODEL_REVIEW_OK"):
        report.update(status="ok", summary="검토 완료", findings=[])
    for line in prompt.splitlines():
        if line.startswith('{"mode"'):
            contract = json.loads(line)
            report['impact_assessment'] = [dict(id=key, disposition='affected', reason='경계값', evidence='a.txt:L1', checks=['경계 확인']) for key in contract['required']]
    print(json.dumps(report))
else:
    print(json.dumps(dict(status="ok",summary="로컬 단계 완료",flags=dict(implementation_design=False,implementation_plan=False,ui_review=False),evidence=["검사 통과"])))
'''


class PullRequestTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.repo = directory / "repo"
        self.repo.mkdir()
        self.fixture = directory / "github.json"
        self.trace = directory / "trace"
        self.env = dict(os.environ, GH_FIXTURE=str(self.fixture), MODEL_TRACE=str(self.trace),
                        PATH=str(directory) + os.pathsep + os.environ["PATH"])
        self.env.pop("BLUE_HARNESS_CHILD", None)
        self.env.pop("BLUE_HARNESS_SCOPE", None)
        for name, source in [("gh", GH), ("codex", MODEL), ("claude", MODEL)]:
            script = directory / name
            script.write_text(source)
            script.chmod(0o755)
        self.git("init", "-q")
        (self.repo / "a.txt").write_text("old\n")
        self.git("add", "a.txt")
        self.git("commit", "-qm", "initial")
        self.base = self.git("rev-parse", "HEAD")
        self.fixture.write_text(json.dumps(dict(base=self.base, head="1"*40, reads=0, posts=[])))

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                       "-c", "commit.gpgsign=false", *args], cwd=self.repo, text=True).strip()

    def cli(self, *args, check=True):
        return subprocess.run([sys.executable, str(SCRIPTS / "blue.py"), *args], env=self.env, cwd=self.repo,
                              text=True, capture_output=True, check=check)

    def test_number_resolution(self):
        self.git("remote", "add", "origin", "https://github.com/demo/project.git")
        result = self.cli("pr", "review", "#7", "--preview")
        self.assertIn("경계값", json.loads(result.stdout)["body"])

    def test_registered_graph_verdict_is_used_on_all_publication_paths(self):
        import blue
        import graph_knowledge
        import pull_requests
        import reports
        self.git("branch", "-M", "main")
        self.git("remote", "add", "origin", "https://github.com/demo/project.git")
        self.env["BLUE_HARNESS_HOME"] = str(self.repo.parent.resolve() / "knowledge-home")
        spec = self.repo.parent / "spec.md"
        spec.write_text("# Checkout\n")
        self.cli("profile", "init")
        self.cli("profile", "create", "example")
        self.cli("project", "register", "example", "shop", "--repo", "api=" + str(self.repo), "--spec", "spec=" + str(spec))
        (self.repo / "a.txt").write_text("new\n")
        self.git("commit", "-qam", "update")
        head = self.git("rev-parse", "HEAD")
        self.data(head=head)
        result = dict(status="ok", summary="Worker code check", findings=[], checked="호출부", limitations="서버 미실행")
        envelope = self.repo.parent / "review.json"
        envelope.write_text(json.dumps(dict(url=URL, base=self.base, head=head, result=result)))
        previous = Path.cwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, previous)

        def cli(*args):
            output = StringIO()
            with patch.dict(os.environ, self.env, clear=True), patch.object(sys, "argv", ["blue.py", "pr", *args]), redirect_stdout(output), redirect_stderr(StringIO()):
                blue.main()
            return output.getvalue()

        for status, conforms in (("unavailable", None), ("incomplete", True), ("ok", False), ("ok", True)):
            with self.subTest(status=status, conforms=conforms), patch.object(graph_knowledge, "pr_candidate", return_value={
                "status": status, "conforms": conforms, "result_id": "fixture", "reason": str(spec), "limitations": [str(spec)]}):
                complete = status == "ok" and conforms is True
                # Independent review and Orca result-file review use the same final verdict.
                with patch.object(pull_requests, "independent", side_effect=lambda project, *args: pull_requests.review_report(project, json.dumps(result))):
                    preview = json.loads(cli("review", URL, "--preview"))
                external = json.loads(cli("review", URL, "--result-file", str(envelope), "--preview"))
                for payload in (preview, external):
                    self.assertIn(f"상태 `{status}`", payload["body"])
                    self.assertEqual("확인한 범위에서 문제 없음" in payload["body"], complete)
                    self.assertNotIn(str(spec), payload["body"])
                    path = Path(payload["local_report_path"])
                    _, data = reports.load(path.parent, path.stem)
                    self.assertEqual(data["review"]["review_status"], "ok" if complete else "blocked")
                    self.assertEqual(data["graph_check"]["reason"], str(spec))
                cli("review", URL, "--result-file", str(envelope))
                self.assertEqual(self.data()["posts"][-1]["body"], external["body"])
                with patch.object(pull_requests, "reuse", return_value={"summary": "QA passed", "comments": []}):
                    summary = json.loads(cli("summarize", URL, "--preview"))
                self.assertIn("지식 그래프 검증", summary["body"])
                self.assertEqual("추가 확인 필요" in summary["body"], not complete)
                missing = json.loads(cli("summarize", URL, "--preview"))
                self.assertIn("기록을 확인할 수 없습니다", missing["body"])

        secret = "PRIVATE_SPEC_EXCERPT " + str(spec)
        finding = dict(path=secret, line=1, side="RIGHT", severity=3, title=secret,
                       impact=secret, evidence=secret, action=secret)
        private = dict(status="rework", summary=secret, findings=[finding], checked=secret,
                       limitations=secret, report={secret: secret})
        envelope.write_text(json.dumps(dict(url=URL, base=self.base, head=head, result=private)))
        graph_result = dict(status="ok", conforms=True, result_id="fixture")
        with patch.object(graph_knowledge, "pr_candidate", return_value=graph_result):
            with patch.object(pull_requests, "independent", side_effect=lambda project, *args:
                              pull_requests.review_report(project, json.dumps(private))):
                preview = json.loads(cli("review", URL, "--preview"))
                cli("review", URL)
            external = json.loads(cli("review", URL, "--result-file", str(envelope), "--preview"))
            cli("review", URL, "--result-file", str(envelope))
            for payload in (preview, external, self.data()["posts"][-1]):
                self.assertNotIn(secret, json.dumps(payload, ensure_ascii=False))
                self.assertEqual(payload["comments"], [])
                self.assertIn("수정 필요 · 지적 1건", payload["body"])
            path = Path(external["local_report_path"])
            _, data = reports.load(path.parent, path.stem)
            self.assertIn(secret, data["review"]["summary"])
            self.assertEqual(data["review"]["comments"][0]["path"], secret)
            with patch.object(pull_requests, "reuse", return_value={"summary": secret, "comments": [],
                                                                    "review_status": "ok"}):
                summary = json.loads(cli("summarize", URL, "--preview"))
                cli("summarize", URL)
                self.assertNotIn(secret, summary["body"])
                self.assertNotIn(secret, self.data()["posts"][-1]["body"])

        import impact_contract
        graph_result["matches"] = [{"node": "urn:checkout", "label": "Checkout"}]
        required = impact_contract.prepare(graph_result, None, "pr-reviewer", "pr-review")["required"]
        unresolved = dict(result, impact_assessment=[dict(id=key, disposition="unresolved", reason="missing",
                          evidence=secret, checks=["verify policy"]) for key in required])
        envelope.write_text(json.dumps(dict(url=URL, base=self.base, head=head, result=unresolved)))
        with patch.object(graph_knowledge, "pr_candidate", return_value=graph_result):
            preview = json.loads(cli("review", URL, "--result-file", str(envelope), "--preview"))
            self.assertIn("추가 확인 필요", preview["body"])
            self.assertNotIn("확인한 범위에서 문제 없음", preview["body"])
            path = Path(preview["local_report_path"])
            _, data = reports.load(path.parent, path.stem)
            self.assertEqual(data["review"]["review_status"], "blocked")
            self.assertEqual(impact_contract.unresolved_ids(data["review"]["knowledge_impact"]), required)

    @unittest.skipUnless(importlib.util.find_spec("rdflib") and importlib.util.find_spec("owlrl") and importlib.util.find_spec("pyshacl"), "optional RDF engine")
    def test_failed_first_branch_review_preserves_full_range_for_next_commit(self):
        self.git("branch", "-M", "main")
        self.env["BLUE_HARNESS_HOME"] = str(self.repo.parent.resolve() / "knowledge-home")
        spec = self.repo.parent / "spec.md"
        spec.write_text("# Checkout\n")
        self.cli("profile", "init")
        self.cli("profile", "create", "example")
        self.cli("project", "register", "example", "shop", "--repo", "api=" + str(self.repo), "--spec", "spec=" + str(spec))
        graph_args = ["graph", "--profile", "example", "--project-id", "shop"]
        initial = json.loads(self.cli(*graph_args, "sync").stdout)
        self.cli(*graph_args, "approve", initial["spec_candidate"], "--note", "Verified spec")

        (self.repo / "a.txt").write_text("new\n")
        (self.repo / "early.txt").write_text("first integrated change\n")
        self.git("add", ".")
        self.git("commit", "-qm", "first integration")
        second = self.git("rev-parse", "HEAD")
        failed = json.loads(self.cli("pr", "branch-review", "main").stdout)
        self.assertEqual((failed["base"], failed["head"], failed["status"]), (self.base, second, "rework"))

        (self.repo / "a.txt").write_text("newer\n")
        self.git("commit", "-qam", "second integration")
        third = self.git("rev-parse", "HEAD")
        synced = json.loads(self.cli(*graph_args, "sync").stdout)
        self.assertEqual([(r["base"], r["head"]) for r in synced["review_ranges"]], [(self.base, third)])

        self.env["MODEL_REVIEW_OK"] = "1"
        partial = json.loads(self.cli("pr", "branch-review", "main", "--base", second).stdout)
        self.assertEqual(partial["status"], "ok")
        self.env["MODEL_EXPECT_DIFF"] = "+first integrated change"
        complete = json.loads(self.cli("pr", "branch-review", "main").stdout)
        self.assertEqual((complete["base"], complete["head"], complete["status"]), (self.base, third, "ok"))
        status = json.loads(self.cli(*graph_args, "status").stdout)
        self.assertEqual([r["complete_range"] for r in status["integration_reviews"]], [True, False, True])
        self.assertEqual(json.loads(self.cli(*graph_args, "sync").stdout)["review_ranges"], [])

    @unittest.skipUnless(importlib.util.find_spec("rdflib") and importlib.util.find_spec("owlrl") and importlib.util.find_spec("pyshacl"), "optional RDF engine")
    def test_registered_pr_and_branch_reports_and_merged_commit_are_local(self):
        self.git("branch", "-M", "main")
        self.git("remote", "add", "origin", "https://github.com/demo/project.git")
        self.env["BLUE_HARNESS_HOME"] = str(self.repo.parent.resolve() / "knowledge-home")
        spec = self.repo.parent / "spec.md"
        spec.write_text("# 결제\n입력 검증 정책\n")
        self.cli("profile", "init")
        self.cli("profile", "create", "example")
        self.cli("project", "register", "example", "shop", "--repo", "api=" + str(self.repo), "--spec", "spec=" + str(spec))
        graph_args = ["graph", "--profile", "example", "--project-id", "shop"]
        self.cli(*graph_args, "sync")
        (self.repo / "a.txt").write_text("new\n")
        self.git("add", "a.txt")
        self.git("commit", "-qm", "merged example")
        head = self.git("rev-parse", "HEAD")
        self.data(head=head)
        review = json.loads(self.cli("pr", "review", URL, "--preview").stdout)
        self.assertTrue(Path(review["local_report_path"]).is_file())
        self.assertFalse(self.data()["posts"])
        branch = json.loads(self.cli("pr", "branch-review", "main", "--base", self.base).stdout)
        self.assertEqual(branch["status"], "rework")
        self.assertTrue(Path(branch["report_path"]).is_file())
        self.data(state="closed", merged=True, merge_commit_sha=head)
        merged = json.loads(self.cli("pr", "review", URL).stdout)
        self.assertEqual(merged["merged_commit"], head)
        self.assertEqual(merged["status"], "rework")
        self.assertTrue(Path(merged["local_report_path"]).is_file())
        self.assertFalse(self.data()["posts"])
        status = json.loads(self.cli(*graph_args, "status").stdout)
        self.assertTrue(status["integration_reviews"])

    def data(self, **updates):
        fixture = json.loads(self.fixture.read_text())
        if updates:
            fixture.update(updates)
            self.fixture.write_text(json.dumps(fixture))
        return fixture

    def test_open_pr_review_and_retry(self):
        for _ in range(2):
            receipt = self.cli("pr", "review", URL, "--runtime", "codex")
            self.assertIn("#receipt", receipt.stdout)
        self.assertEqual(self.trace.read_text().splitlines(), ["codex", "codex"])
        posts = self.data()["posts"]
        self.assertEqual(len(posts), 1)
        self.assertIn("수정 필요 · 지적 1건", posts[0]["body"])
        self.assertIn("기기 테스트 미실행", posts[0]["body"])
        self.assertIn("수정 및 확인 방법", posts[0]["comments"][0]["body"])
        self.assertEqual(posts[0]["commit_id"], "1"*40)
        self.assertEqual(posts[0]["comments"][0]["line"], 1)
        self.assertEqual(posts[0]["endpoint"], "repos/demo/project/pulls/7/reviews")

    def test_changed_revision_and_preview(self):
        preview = self.cli("pr", "review", URL, "--preview")
        self.assertEqual(json.loads(preview.stdout)["event"], "COMMENT")
        self.data(move=True, reads=0)
        result = self.cli("pr", "review", URL, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("base 또는 head", result.stderr)
        self.assertFalse(self.data()["posts"])

    def test_creation_summary_reuses_only_the_reviewed_patch(self):
        (self.repo / "a.txt").write_text("new\n")
        run = json.loads(self.cli("workflow", "start", "implementation", "--task", "수정").stdout)
        self.assertEqual(run["state"], "completed")
        self.git("commit", "-qam", "reviewed")
        self.data(head=self.git("rev-parse", "HEAD"))
        calls = self.trace.read_text()
        self.cli("pr", "summarize", URL, "--run-id", run["id"])
        self.assertEqual(self.trace.read_text(), calls)
        entry = self.data()["posts"][0]
        self.assertIn("작업 중 리뷰·QA 재사용", entry["body"])
        self.assertIn("검사 통과", entry["body"])
        (self.repo / "a.txt").write_text("further change\n")
        self.git("commit", "-qam", "changed")
        self.data(head=self.git("rev-parse", "HEAD"))
        self.cli("pr", "summarize", URL, "--run-id", run["id"], "--runtime", "claude")
        self.assertEqual(self.trace.read_text(), calls)
        self.assertEqual(len(self.data()["posts"]), 1)
        self.assertIn("기록을 확인할 수 없습니다", self.data()["posts"][0]["body"])
        self.assertNotIn("검사 통과", self.data()["posts"][0]["body"])

    def test_orca_revision_bound_handoff(self):
        path = self.repo.parent / "envelope.json"
        envelope = dict(url=URL, base=self.base, head="1"*40, result=dict(status="ok", summary="통과", findings=[], checked="호출부 대조", limitations="서버 미실행"))
        path.write_text(json.dumps(envelope))
        self.cli("pr", "review", URL, "--result-file", str(path))
        self.assertFalse(self.trace.exists())
        self.assertIn("확인한 범위에서 문제 없음", self.data()["posts"][0]["body"])
        self.data(head="a"*40)
        self.assertNotEqual(self.cli("pr", "review", URL, "--result-file", str(path), check=False).returncode, 0)
        self.assertEqual(len(self.data()["posts"]), 1)

    def test_review_scope_and_runtime(self):
        (self.repo / ".blue-harness.json").write_text(json.dumps({"primary": "claude", "agents": {"reviewer": "codex"}}))
        self.assertEqual(self.cli("resolve", "pr-reviewer", "--host", "claude").stdout.strip(), "codex")
        self.cli("pr", "summarize", URL)
        self.assertFalse(self.trace.exists())
        post, = self.data()["posts"]
        self.assertTrue(post["endpoint"].endswith("/issues/7/comments"))

    def test_incomplete_report_does_not_publish_a_clean_verdict(self):
        path = self.repo.parent / "incomplete.json"
        report = dict(status="blocked", summary="필수 자료 확인 필요", checked="호출부", limitations="계약 파일 누락", findings=[])
        def write():
            path.write_text(json.dumps(dict(url=URL, base=self.base, head="1"*40, result=report)))
        write()
        preview = self.cli("pr", "review", URL, "--result-file", str(path), "--preview")
        self.assertIn("추가 확인 필요", json.loads(preview.stdout)["body"])
        del report["checked"]
        write()
        self.assertNotEqual(self.cli("pr", "review", URL, "--result-file", str(path), check=False).returncode, 0)
        self.assertFalse(self.data()["posts"])

    def test_project_rules_and_unanchored_finding(self):
        state = self.repo / ".blue-harness"
        state.mkdir()
        (self.repo / "REVIEW.md").write_text("주문 계약을 확인한다.")
        (state / "rules.json").write_text(json.dumps({"roles": {
            "reviewer": {"instructions": ["공통 리뷰 기준"]},
            "pr-reviewer": {"instructions": ["PR 리뷰 기준"]}
        }}))
        rules = json.loads(self.cli("rules", "show", "--role", "pr-reviewer", "--skill", "pr-review").stdout)
        self.assertIn("REVIEW.md", rules["references"])
        self.assertEqual(rules["instructions"], ["공통 리뷰 기준", "PR 리뷰 기준"])
        finding = dict(severity=2, title="재시도 오류", path="api.md", impact="주문 중복", evidence="계약 누락", action="재시도 검사")
        report = dict(status="rework", summary="두 경로를 수정하세요.", checked="주문 계약", limitations="결제망 미실행",
                      findings=[finding, dict(finding, severity=4, title="주문 소실", line=1, side="RIGHT")])
        path = self.repo.parent / "findings.json"
        path.write_text(json.dumps(dict(url=URL, base=self.base, head="1"*40, result=report)))
        payload = json.loads(self.cli("pr", "review", URL, "--result-file", str(path), "--preview").stdout)
        self.assertLess(payload["body"].index("주문 소실"), payload["body"].index("재시도 오류"))
        self.assertIn("계약 누락", payload["body"])
        self.assertEqual(len(payload["comments"]), 1)
