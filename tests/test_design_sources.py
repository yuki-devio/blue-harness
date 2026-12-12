from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_design_approval import solid_png

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_master
import design_schedule
import design_sources


class TeamDesignTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()
        self.ws = self.parent/"workspace"
        self.ws.mkdir()
        self.origin = self.parent/"upstream"
        self.origin.mkdir()
        self.git(self.origin, "init", "-q", "-b", "main")
        self.git(self.origin, "config", "user.name", "First Author")
        self.git(self.origin, "config", "user.email", "fixture@example.invalid")
        self.folder = self.origin/"design"
        self.folder.mkdir()
        self.png("screen", 10)
        self.png("unchanged", 22)
        self.commit()
        self.local = self.parent/"working"
        self.git(self.parent, "clone", "-q", str(self.origin), str(self.local))

    @staticmethod
    def git(folder, *args):
        return subprocess.check_output(["git", "-C", str(folder), *args], text=True).strip()

    def png(self, name, value):
        (self.folder/(name+".png")).write_bytes(solid_png(16, 20, bytes([value]*3)))

    def commit(self):
        self.git(self.origin, "add", ".")
        self.git(self.origin, "commit", "--quiet", "-m", "update design")

    def index(self):
        return json.loads((design_master.directory(self.ws)/"index.json").read_text())

    def test_fetches_teammate_changes_without_touching_checkout_or_manual_history(self):
        key = design_sources.link(self.ws, self.local/"design")
        self.assertFalse(design_sources.sync(self.ws, key)[key]["error"])
        self.git(self.origin, "config", "user.name", "Second Author")
        self.png("screen", 33)
        self.commit()
        screen = self.local/"design/screen.png"
        screen.write_text("uncommitted local work")
        self.assertEqual(design_sources.sync(self.ws, due=True), {})
        self.assertFalse(design_sources.sync(self.ws, key)[key]["error"])
        idx = self.index()
        lane = "team/"+key+"/"
        history = idx["screens"][lane+"screen.png"]["history"]
        self.assertEqual([rev["author"] for rev in history], ["First Author", "Second Author"])
        self.assertEqual(history[-1]["commit"], self.git(self.origin, "rev-parse", "HEAD"))
        self.assertEqual(len(idx["screens"][lane+"unchanged.png"]["history"]), 1)
        self.assertEqual(screen.read_text(), "uncommitted local work")
        self.assertEqual(self.git(self.local, "rev-list", "--count", "HEAD"), "1")
        (self.folder/"screen.png").unlink()
        self.commit()
        design_sources.sync(self.ws, key)
        self.assertFalse(self.index()["screens"][lane+"screen.png"]["history"][-1]["states"])
        self.origin.rename(self.parent/"offline")
        self.assertTrue(design_sources.sync(self.ws, key)[key]["error"])
        self.assertEqual(self.index()["screens"][lane+"screen.png"]["history"][-1]["version"], 3)

    def test_private_reader_is_independent_of_plugin_cache(self):
        key = design_sources.link(self.ws, self.local/"design", local=True)
        args = design_schedule.prepare(self.ws)
        subprocess.run(args, check=True)
        idx = self.index()
        self.assertFalse(idx["sources"][key]["error"])
        board = design_master.directory(self.ws)
        self.assertTrue((board/"service.pen").is_file())
        self.assertIn("First Author", (board/"atlas.js").read_text())
        self.assertEqual(subprocess.run(args).returncode, 0)
        self.assertEqual(idx, self.index())
        with patch.object(design_sources, "capture", side_effect=ValueError("offline")):
            self.assertTrue(design_sources.sync(self.ws)[key]["error"])
        self.assertEqual(idx["screens"], self.index()["screens"])
