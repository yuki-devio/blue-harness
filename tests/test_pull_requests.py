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
    response = dict(state="open", base={"sha":data["base"]}, head={"sha":data["head"]})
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
    assert "+new" in prompt
    print(json.dumps(dict(status="rework", summary="경계값 수정 필요", comments=[
        dict(path="a.txt", line=1, side="RIGHT", body="경계값 확인")])))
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
        self.assertEqual(self.trace.read_text(), calls + "claude\n")
        self.assertEqual(len(self.data()["posts"]), 1)
        self.assertIn("독립 PR 리뷰", self.data()["posts"][0]["body"])
        self.assertNotIn("검사 통과", self.data()["posts"][0]["body"])

    def test_orca_revision_bound_handoff(self):
        path = self.repo.parent / "envelope.json"
        envelope = dict(url=URL, base=self.base, head="1"*40, result=dict(status="ok", summary="통과", comments=[]))
        path.write_text(json.dumps(envelope))
        self.cli("pr", "review", URL, "--result-file", str(path))
        self.assertFalse(self.trace.exists())
        self.data(head="a"*40)
        self.assertNotEqual(self.cli("pr", "review", URL, "--result-file", str(path), check=False).returncode, 0)
        self.assertEqual(len(self.data()["posts"]), 1)
