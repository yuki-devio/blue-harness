import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_approval
import design_master as master
import workflow


class DesignProjectionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = workflow.database(self.root)
        self.addCleanup(self.db.close)
        self.base = master.directory(self.root)
        self.archive = self.base.parent / "ui-reviews"
        self.archive.mkdir()
        self.processes = []

    def register(self, run, db=None):
        board = (f'<section id="legacy">{run}</section>').encode()
        path = self.archive / (run + ".html")
        path.write_bytes(board)
        revision = hashlib.sha256(board).hexdigest()
        db = self.db if db is None else db
        with db:
            db.execute("INSERT INTO ui_reviews VALUES(?,?,?,?,?)", (run, "v1", revision, path.name, "승인"))
            master.register(db, run, revision, ".")
        return path

    def test_cli_exits_with_closed_output_pipes_while_render_is_waiting(self):
        self.register("terminal")
        code = ("import sys; from pathlib import Path; import design_master; "
                "print(design_master.queue_projection(Path(sys.argv[1]))['state'])")
        with (self.base / ".lock").open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            caller = subprocess.run([sys.executable, "-c", code, str(self.root)], cwd=SCRIPTS,
                                    check=True, capture_output=True, text=True, timeout=3)
            self.assertEqual(caller.stdout.strip(), "queued")
            self.assertEqual(master.report(self.root)["projection"]["count"], 1)
        with (self.base / ".projection.lock").open("a") as renderer:
            fcntl.flock(renderer, fcntl.LOCK_EX)
        self.assertEqual(master.report(self.root)["projection"]["count"], 0)

    def test_detached_process_retries_after_interruption(self):
        self.register("first")
        popen = subprocess.Popen

        def launch(*args, **opts):
            self.assertTrue(opts["start_new_session"])
            self.assertEqual([opts[k] for k in ("stdin", "stdout", "stderr")], [subprocess.DEVNULL] * 3)
            child = popen(*args, **opts)
            self.processes.append(child)
            return child

        with patch.object(master.subprocess, "Popen", side_effect=launch):
            with (self.base / ".lock").open("a") as guard:
                fcntl.flock(guard, fcntl.LOCK_EX)
                self.assertEqual(master.queue_projection(self.root)["state"], "queued")
                first = self.processes[0]
                self.assertEqual(os.getsid(first.pid), first.pid)
                self.register("second")
                master.queue_projection(self.root)
                self.assertEqual(len(self.processes), 1)
                self.assertEqual(master.report(self.root)["projection"]["count"], 2)
                first.kill()
                first.wait(timeout=10)
                master.queue_projection(self.root)
            self.assertEqual(len(self.processes), 2)
            self.assertEqual(self.processes[1].wait(timeout=10), 0)
        self.assertEqual(master.report(self.root, self.db)["projection"],
                         dict(state="current", count=0, errors={}))
        self.assertTrue((self.base / "atlas.js").is_file())

    def test_approval_arriving_during_render_is_drained_without_another_process(self):
        self.register("first")
        fd = os.open(self.base / ".projection.lock", os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        read_board = design_approval.read_board
        visited = []

        def render(path, revision, assets):
            visited.append(path.stem)
            if path.stem == "first":
                self.db.execute("PRAGMA busy_timeout=200")
                self.register("second", self.db)
                master.queue_projection(self.root)
            return read_board(path, revision, assets)

        with patch.object(design_approval, "read_board", side_effect=render), patch.object(master.subprocess, "Popen") as launch:
            master._worker(self.root, fd)
            launch.assert_not_called()
        self.assertEqual(visited, ["first", "second"])
        self.assertEqual(master.report(self.root)["pending"], {})

    def test_spawn_and_render_failures_remain_visible_until_manual_retry(self):
        path = self.register("run")
        original = path.read_bytes()
        with patch.object(master.subprocess, "Popen", side_effect=OSError("spawn unavailable")):
            self.assertEqual(master.queue_projection(self.root)["state"], "failed")
        self.assertIn("spawn unavailable", master.report(self.root)["projection"]["errors"]["worker"])
        path.write_bytes(b"modified")
        result = master.sync_approvals(self.root, self.db)
        self.assertIn("SHA-256", next(iter(result["pending"].values())))
        self.assertEqual(master.report(self.root)["projection"]["errors"], result["pending"])
        path.write_bytes(original)
        with patch.object(master, "canvas", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                master.sync_approvals(self.root, self.db)
        self.assertEqual(master.report(self.root)["projection"]["count"], 1)
        self.assertEqual(master.sync_approvals(self.root, self.db)["pending"], {})
        self.assertEqual(master.report(self.root)["projection"]["state"], "current")
