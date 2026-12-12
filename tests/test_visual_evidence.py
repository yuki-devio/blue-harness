import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_design_approval import solid_png

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import visual_evidence as evidence


class VisualEvidenceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "product"
        self.source.mkdir()
        self.folder = evidence.evidence_dir(self.root, "issue-2")
        self.run = dict(id="issue-2", ui_change=dict(level="visual", rule_id="copy",
                        approved_rule="기존 버튼의 문구·색상", screens=["reader"], checks=["버튼 확인"],
                        files=["index.html"]))
        self.state = dict(screen_id="reader", state_id="default", platform="mobile-web", viewport=[390, 844],
                          before="before.html", after="after.html", regions=[[10,20,30,10]],
                          observation="버튼의 변경된 문구를 확인했습니다.")
        self.manifest = dict(rule_id="copy", interaction_unchanged=True,
                             checks={"버튼 확인":"버튼이 같은 위치에 있고 목적지가 같습니다."}, states=[self.state])

    def capture(self, name, *args):
        subprocess.run([sys.executable, str(SCRIPTS/"ui_capture.py"), "--source", str(self.source),
                        "--output", str(self.folder/name), *args], check=True, capture_output=True)

    def standard(self):
        self.page = self.source / "index.html"
        self.page.write_text('<link rel="stylesheet" href="index.css"><button>닫기</button>')
        (self.source/"index.css").write_text("button{color:blue}")
        self.run["visual_baseline"] = evidence.baseline(self.source, ["index.html"])
        self.capture("before.html", "--html", "index.html")
        self.page.write_text('<link rel="stylesheet" href="index.css"><button>창 닫기</button>')
        self.capture("after.html", "--html", "index.html")

    def publish(self):
        (self.folder/"visual-evidence.json").write_text(json.dumps(self.manifest))
        return evidence.publish(self.root, self.run, self.source, self.folder)

    def test_before_and_final_static_pages_and_rework_history(self):
        self.standard()
        report = self.publish()
        path = Path(report["path"])
        html = path.read_text()
        for item in ("버튼 확인", "최종 제품", "기존 버튼의 문구·색상", "reader", "창 닫기", "button{color:blue}", "source-html"):
            self.assertIn(item, html)
        self.assertEqual(report, self.publish())
        self.page.write_text(self.page.read_text().replace("창 닫기", "목록 닫기"))
        with self.assertRaisesRegex(ValueError, "소스 해시"):
            self.publish()
        self.capture("after-2.html", "--html", "index.html")
        self.state["after"] = "after-2.html"
        revised = self.publish()
        self.assertNotEqual(revised["revision"], report["revision"])
        self.assertEqual(path.read_text(), html)
        self.assertIn("목록 닫기", Path(revised["path"]).read_text())

    def test_external_or_modified_evidence_and_changed_scope_fail(self):
        self.standard()
        with self.assertRaisesRegex(ValueError, "근거 폴더"):
            evidence.publish(self.root, self.run, self.source, self.root)
        self.manifest["interaction_unchanged"] = False
        with self.assertRaisesRegex(ValueError, "전체 UI"):
            self.publish()
        self.manifest["interaction_unchanged"] = True
        self.state["screen_id"] = "other"
        with self.assertRaisesRegex(ValueError, "모든 화면"):
            self.publish()
        self.state["screen_id"] = "reader"
        (self.folder/"before.html").write_text("made up")
        with self.assertRaisesRegex(ValueError, "캡처 영수증"):
            self.publish()

    def test_checks_current_and_original_source_hashes_on_both_pngs(self):
        self.run["ui_change"]["files"] = ["actual.png"]
        image = self.source / "actual.png"
        image.write_bytes(solid_png(78, 50, b"\x01\x02\x03"))
        self.run["visual_baseline"] = evidence.baseline(self.source, ["actual.png"])
        cmd = ["--file", "actual.png", "--", sys.executable, "-c",
               "import sys; from pathlib import Path; sys.stdout.buffer.write(Path('actual.png').read_bytes())"]
        self.capture("before.png", *cmd)
        image.write_bytes(solid_png(78, 50, b"\x04\x05\x06"))
        self.capture("after.png", *cmd)
        self.state.update(before="before.png", after="after.png", viewport=[39,25], pixel_ratio=2)
        self.assertEqual(self.publish()["states"], 1)
        self.state["viewport"] = [39,30]
        with self.assertRaisesRegex(ValueError, "실제 크기"):
            self.publish()
        self.state["viewport"] = [39,25]
        path = self.folder/"before.capture.json"
        receipt = json.loads(path.read_text())
        receipt["files"]["actual.png"] = self.publish()["source_files"]["actual.png"]
        path.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, "소스 해시"):
            self.publish()

    def test_orca_cli_preserves_first_snapshot_and_archives_each_revision_once(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        config = self.source/".blue-harness.json"
        policy = dict(preapproved_rules={"copy":"기존 버튼의 문구·색상"},
                      mappings=[dict(screen_id="reader", code=["index.html"], design="team/reader.pen")])
        config.write_text(json.dumps(dict(ui_review=policy)))
        issue = "https://github.com/demo/repo/issues/4"
        keys = ["--run-id", "design1", "--project", "product", "--issue-url", issue]
        opts = ["--rule-id","copy","--screen","reader","--check","버튼 확인","--file","index.html"]
        def cli(*args, check=True):
            result = subprocess.run([sys.executable, str(SCRIPTS/"blue.py"), "workflow", *args],
                                    cwd=self.root, text=True, capture_output=True)
            if check:
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)
            self.assertNotEqual(result.returncode, 0)
            return result.stderr

        page = self.source/"index.html"
        page.write_text("<button>닫기</button>")
        first = cli("visual-baseline", *keys, *opts)
        self.folder = Path(first["directory"])
        self.capture("before.html", "--html", "index.html")
        page.write_text("<button>창 닫기</button>")
        second = cli("visual-baseline", *keys, *opts)
        self.assertEqual(first["visual_baseline"], second["visual_baseline"])
        self.assertIn("다릅니다", cli("visual-baseline", *keys[:-1], issue+"8", *opts, check=False))
        self.assertIn("visual-baseline", cli("visual-publish", *keys[:-1], issue+"8", check=False))
        self.capture("after.html", "--html", "index.html")
        (self.folder/"visual-evidence.json").write_text(json.dumps(self.manifest))
        result = cli("visual-publish", *keys)
        self.assertEqual(result, cli("visual-publish", *keys))
        rows = cli("ui-reviews", "--issue", "demo/repo#4")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"],rows[0]["path"]), ("구현 전후 검증",result["path"]))
        inbox = cli("design-inbox")
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]["targets"], {"reader":"team/reader.pen"})
        policy["preapproved_rules"].clear()
        config.write_text(json.dumps(dict(ui_review=policy)))
        self.assertIn("승인 규칙", cli("visual-publish", *keys, check=False))
