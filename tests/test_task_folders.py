import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"))
import activity
import task_folders


class TaskFoldersTest(unittest.TestCase):
    def test_issue_run_and_all_revisions_are_grouped(self):
        with tempfile.TemporaryDirectory() as tmp, sqlite3.connect(":memory:") as db:
            runtime = Path(tmp).resolve() / ".blue-harness/runtime"
            db.executescript("""
                CREATE TABLE run_issues(run,repository,number);
                INSERT INTO run_issues VALUES ('aaaa','team/app',5);
                CREATE TABLE ui_reviews(run,version,path,status);
                INSERT INTO ui_reviews VALUES ('aaaa','1','aaaa/1/comparison.html','승인');
                CREATE TABLE reports(id,run,step,status);
            """)
            revision = runtime / "ui-reviews/aaaa/1"
            revision.mkdir(parents=True)
            for name in ["comparison.html", "draft.pen"]:
                (revision / name).write_text(name)
            second = revision.with_name("2")
            second.mkdir()
            run = dict(task="상품 사진과 배송", ui_draft=str(second))
            folder = task_folders.publish(db, runtime, "aaaa", run, [])
            self.assertEqual(folder, runtime / "tasks/aaaa")
            self.assertEqual((folder / "ui/1/draft.pen").read_text(), "draft.pen")
            self.assertEqual((folder / "ui/2").resolve(), second)
            self.assertIn("team/app#5", (folder / "README.md").read_text())
            self.assertTrue((folder / "artifacts").is_dir())
            self.assertEqual((runtime / "tasks/by-issue/team/app/5/aaaa").resolve(), folder)
            self.assertEqual(task_folders.publish(db, runtime, "aaaa", run, []), folder)
            external = task_folders.publish(db, runtime, "orca:../../1", None,
                        ["1 | " + activity.COORDINATOR + json.dumps(dict(task="Orca 상품 등록"))])
            self.assertEqual(external.parent, folder.parent)
            self.assertIn("Orca 상품 등록", (external / "README.md").read_text())
