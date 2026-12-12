import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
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
    response = dict(title="결제 흐름 변경", body="PR 인수 조건", state="open", base={"sha":data["base"]}, head={"sha":data["head"]})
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
    assert "+new" in prompt and "위임된 역할 — pr-reviewer" in prompt and "PR 인수 조건" in prompt
    print(json.dumps(dict(status="rework", summary="경계값 수정 필요", checked="입력 분기", limitations="기기 테스트 미실행", findings=[
        dict(path="a.txt", line=1, side="RIGHT", severity=2, title="경계값 오류", impact="0 입력이 실패", evidence="0 제외", action="0 입력 검사")])))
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
