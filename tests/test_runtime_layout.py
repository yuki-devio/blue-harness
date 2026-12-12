from contextlib import closing
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import runtime_layout
import task_folders
import workflow


class RuntimeLayoutTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.rt = self.root / ".blue-harness/runtime"
        self.rt.mkdir(parents=True)

    def cli(self, *args):
        out = subprocess.run([sys.executable, str(SCRIPTS / "blue.py"), "workflow", "organize-runtime", *args],
                             cwd=self.root, text=True, capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_preview_index_move_and_backfill(self):
        log = self.rt / "issue-6-build.log"
        log.write_text("build passed")
        folder = self.rt / "issue-6-capture"
        folder.mkdir()
        (folder / "view.png").write_bytes(b"image")
        self.assertEqual(len(self.cli()["entries"]), 2)
        self.assertFalse((self.rt / "tasks").exists())
        with closing(workflow.database(self.root)) as db, db:
            db.execute("INSERT INTO events(run,message) VALUES(?,?)", ("orca:task", "[2025-01-01] call"))
        indexed = self.cli("--apply")
        self.assertIn("orca:task", indexed["indices"], indexed)
        self.assertTrue((task_folders.directory(self.rt, "orca:task") / "README.md").is_file())
        group = self.rt / "tasks/by-issue/issue-6/artifacts"
        self.assertEqual((group / log.name).resolve(), log)
        self.assertTrue((group / folder.name).is_symlink())
        self.cli("--offline", "--apply")
        self.assertFalse(log.exists())
        self.assertFalse((group / folder.name).is_symlink())
        self.assertEqual((group / log.name).read_text(), "build passed")
        self.assertEqual((group / folder.name / "view.png").read_bytes(), b"image")
        self.assertEqual(self.cli("--offline", "--apply")["entries"], [])

    def test_new_and_active_legacy_locks(self):
        with workflow.lock(self.root, "a"):
            with self.assertRaises(ValueError):
                with workflow.lock(self.root, "a"):
                    pass
        name = hashlib.sha256(b"a").hexdigest() + ".lock"
        self.assertTrue((self.rt / "locks" / name).is_file())
        (self.rt / "locks" / name).rename(self.rt / name)
        with (self.rt / name).open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(runtime_layout.lock_path(self.rt, "b").parent, self.rt)
            result = self.cli("--apply", "--offline")
            self.assertTrue(result["warnings"])
            self.assertTrue((self.rt / name).exists())
        self.cli("--apply", "--offline")
        self.assertFalse((self.rt / name).exists())
        self.assertEqual(runtime_layout.lock_path(self.rt, "b").parent, self.rt / "locks")

    def test_offline_preserves_known_references_active_issues_and_conflicts(self):
        for name in ("issue-6-keep.log", "issue-7-live.log", "issue-8-other.log"):
            (self.rt / name).write_text("old")
        (self.rt / "issue-6-host-capture").mkdir()
        (self.rt / "issue-6-inspect-board.mjs").write_text("const target = './issue-6-host-capture/after.png';")
        (self.rt / "reports").mkdir()
        (self.rt / "reports/old.html").write_text(str(self.rt / "issue-6-keep.log"))
        conflict = self.rt / "tasks/by-issue/issue-8/artifacts/issue-8-other.log"
        conflict.parent.mkdir(parents=True)
        conflict.write_text("different")
        with closing(workflow.database(self.root)) as db, db:
            db.execute("INSERT INTO runs(id,data) VALUES(?,?)", ("inprogress", json.dumps({"id":"inprogress","state":"waiting","history":[]})))
            db.execute("INSERT INTO run_issues VALUES('inprogress','org/repo',7,'assigned')")
        report = self.cli("--offline", "--apply")
        self.assertTrue(all(x["reason"] for x in report["entries"]))
        self.assertTrue((self.rt / "issue-6-keep.log").exists())
        self.assertTrue((self.rt / "issue-7-live.log").exists())
        self.assertTrue((self.rt / "issue-6-host-capture").is_dir())
        self.assertEqual(conflict.read_text(), "different")
