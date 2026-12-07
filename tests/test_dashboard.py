import json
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
                self.assertIn("아직 실행 기록", get(""))
                self.assertFalse((root / ".blue-harness/runtime").exists())

                def workflow(*args):
                    return subprocess.check_output([sys.executable, str(CLI), "workflow", *args], cwd=root, text=True)

                run_id = "orca:run/1"
                workflow("orca-run", "run/1", "--event", "started", "--task", "환불 <테스트>")
                common = ["--run-id", "run/1", "--runtime", "codex"]
                workflow("announce", "auto", "--step", "route", "--dispatch", "router-1", "--event", "started", *common)
                workflow("announce", "implementation", "--step", "implement", "--dispatch", "dev-1",
                         "--event", "started", "--parent-dispatch", "router-1", "--policy-decision", "14일 허용",
                         "--issue-url", "https://github.com/demo/app/issues/82", *common)
                query = "?" + urlencode({"id": run_id})
                index = get("")
                self.assertIn('href="/run' + query + '"', index)
                self.assertIn("환불 &lt;테스트&gt;", index)
                detail = get("run" + query)
                self.assertIn("Orca 오케스트레이터", detail)
                self.assertIn("정책 인계 수신 · 14일 허용", detail)
                self.assertIn("demo/app#82", detail)
                self.assertNotIn("<테스트>", detail)
                document = Path(workflow("journal", run_id, "--save").strip())
                markdown = get("journal" + query)
                self.assertEqual(markdown, document.read_text())
                self.assertIn("    - **업무 분류 에이전트**", markdown)
                self.assertIn("        - **개발 에이전트**", markdown)
                workflow("orca-run", "run/1", "--event", "completed", "--task", "환불 <테스트>")
                self.assertIn('status completed', get(""))
                archive = document.parent / "old.md"
                archive.write_text("# 예전 문서\n<script>bad()</script>")
                self.assertIn("old.md", get(""))
                self.assertIn("&lt;script&gt;", get("archive?id=old.md"))
                for path in ["run?id=unknown", "archive?id=..%2Fold.md", "archive?id=..%2Fworkflows.sqlite3"]:
                    with self.assertRaises(HTTPError) as error:
                        get(path)
                    self.assertEqual(error.exception.code, 404)
            finally:
                server.terminate()
                server.wait(timeout=5)
                server.stdout.close()
