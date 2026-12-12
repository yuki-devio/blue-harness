import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_audit


class DesignAuditTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "product"
        self.owner = self.repo / "apps/web"
        self.owner.mkdir(parents=True)
        self.run_git("init", "-q", "-b", "main")
        self.run_git("config", "user.name", "Team Developer")
        self.run_git("config", "user.email", "fixture@example.invalid")
        self.src = self.owner / "src"
        self.src.mkdir()
        self.design = self.repo / "design.md"
        self.design.write_text("원본 시안")
        self.mapping = dict(screen_id="account", code=["src/**/*.tsx"], design="product/design.md")
        self.config([self.mapping])
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        (self.src/"old.tsx").write_text("old")
        self.other = self.repo / "apps/api/src"
        self.other.mkdir(parents=True)
        (self.other / "unrelated.tsx").write_text("unrelated")
        self.first = self.commit()

    def config(self, entries):
        (self.owner/".blue-harness.json").write_text(json.dumps({"ui_review":{"mappings":entries}}))

    def run_git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def commit(self):
        self.run_git("add", ".")
        self.run_git("commit", "-q", "-m", "changed outside harness")
        return self.run_git("rev-parse", "HEAD")

    def audit(self, base=None):
        return design_audit.audit(self.root, self.owner, self.db, base)

    def test_feature_base_and_monorepo_globs_handle_rename_delete_and_design_changes(self):
        self.run_git("switch", "-q", "-c", "feature/account")
        self.assertEqual(self.audit(self.first), [])
        self.assertEqual(self.audit(), [])
        (self.other / "unrelated.tsx").write_text("외부 팀 변경")
        self.commit()
        self.assertEqual(self.audit(), [])
        (self.src/"nested").mkdir()
        (self.src/"old.tsx").rename(self.src/"nested/new.tsx")
        self.design.write_text("변경된 시안")
        head = self.commit()
        row, = self.audit()
        self.assertEqual(row["base"], self.first)
        self.assertEqual(row["code_commit"], head)
        self.assertEqual({(v["path"], v["change"]) for v in row["code_paths"]},
                         {("src/nested/new.tsx","A"), ("src/old.tsx","D")})
        self.assertEqual((row["design_state"], row["design_commit"], row["decision"]), ("committed",head,"pending"))
        self.assertTrue(row["design_changed_in_range"])
        self.assertEqual(self.audit(self.first), self.audit())
        (self.src/"nested/new.tsx").unlink()
        self.design.unlink()
        self.commit()
        row, = self.audit(head)
        self.assertEqual(row["code_paths"], [dict(path="src/nested/new.tsx", change="D")])
        self.assertEqual(row["design_state"], "missing")
        self.assertTrue(row["needs_review"])

    def test_default_branch_latest_code_decision_and_source_identity(self):
        (self.src/"old.tsx").unlink()
        head = self.commit()
        self.design.write_text("수정")
        latest = self.commit()
        row, = self.audit()
        self.assertEqual((row["code_commit"],row["design_commit"]), (head,latest))
        self.assertEqual(row["code_paths"], [dict(path="src/old.tsx",change="D")])
        receipt = design_audit.acknowledge(self.db,self.root,self.owner,"account",head,"디자인 팀 확인 대기",
                                          "deferred",row["evidence"])
        self.assertEqual(receipt["decision"],"deferred")
        row, = self.audit()
        self.assertEqual((row["decision"],row["needs_review"]), ("deferred",False))
        design_audit.acknowledge(self.db,self.root,self.owner,"account",head,"원본과 일치")
        self.assertEqual(self.audit()[0]["decision"], "confirmed")
        self.design.write_text("새 로컬 시안")
        row2, = self.audit()
        self.assertEqual((row2["decision"],row2["design_state"]), ("pending","modified"))
        self.assertNotEqual(row["evidence"],row2["evidence"])
        with self.assertRaisesRegex(ValueError, "바뀌었습니다"):
            design_audit.acknowledge(self.db,self.root,self.owner,"account",head,"확인",expected_evidence=row["evidence"])
        with self.assertRaisesRegex(ValueError, "최신 코드"):
            design_audit.acknowledge(self.db,self.root,self.owner,"account",self.first,"확인")

    def test_new_screen_outside_registered_mapping_is_visible_to_pr_check(self):
        config = dict(mappings=[dict(self.mapping, code=["src/old.tsx"])], ui_paths=["src/**/*.tsx"])
        (self.owner / ".blue-harness.json").write_text(json.dumps(dict(ui_review=config)))
        (self.src / "profile.tsx").write_text("new screen")
        self.commit()
        row, = self.audit(self.first)
        self.assertEqual((row["decision"], row["needs_review"]), ("unmapped", True))
        self.assertEqual(row["code_paths"], [dict(change="A", path="src/profile.tsx")])

    def test_unconfigured_scope_and_unsafe_globs(self):
        self.config([])
        row, = self.audit()
        self.assertEqual((row["decision"],row["needs_review"]), ("unconfigured",True))
        for path in ["../api/*.tsx", ":(exclude)**", "-n", "/tmp/a", "src/../x", "src//evil"]:
            with self.subTest(path=path):
                self.config([dict(self.mapping,code=[path])])
                with self.assertRaisesRegex(ValueError, "상대 경로"):
                    self.audit()
        self.config([dict(self.mapping,code=["src/*.tsx"])])
        self.run_git("switch", "-q", "-c", "feature/nested")
        (self.src / "deep").mkdir()
        (self.src / "deep/moved.tsx").write_text("새 파일")
        self.commit()
        self.assertEqual(self.audit(), [])

    def test_checked_in_receipt_in_a_clean_clone_requires_exact_identity_and_reviewer(self):
        row, = self.audit()
        receipt = design_audit.acknowledge(self.db,self.root,self.owner,"account",row["code_commit"],"화면 원본 확인",
                                          expected_evidence=row["evidence"])["reviewed"]
        self.assertEqual(set(receipt), {"code_commit","evidence","reviewer","decision","note"})
        self.config([dict(self.mapping, reviewed=receipt)])
        self.commit()
        checkout = self.root / "fresh"
        checkout.mkdir()
        subprocess.run(["git","clone","-q",str(self.repo),str(checkout/"product")], check=True)
        workspace = checkout/"product/apps/web"
        row, = design_audit.audit(checkout,workspace,None)
        self.assertEqual((row["decision"], row["decision_source"], row["needs_review"]), ("confirmed","project",False))
        for field, value in (("code_commit","0"*40), ("evidence","f"*64), ("reviewer",""), ("decision","ok")):
            with self.subTest(field=field):
                cfg = dict(self.mapping, reviewed=dict(receipt, **{field: value}))
                (workspace/".blue-harness.json").write_text(json.dumps({"ui_review":{"mappings":[cfg]}}))
                row, = design_audit.audit(checkout,workspace,None)
                self.assertEqual((row["decision"],row["needs_review"]), ("pending",True))
