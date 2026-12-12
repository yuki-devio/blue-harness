from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_changes
import design_master
import design_sources
from test_design_approval import solid_png


class DesignChangesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "workspace"
        self.root.mkdir()
        self.key = "team/source/account"

    def test_real_synced_png_pin_and_read_while_writer_holds_lock(self):
        origin = self.root.parent / "guide"
        origin.mkdir()
        image = origin / "screen.png"
        image.write_bytes(solid_png(8, 8, b"\x77\x77\x77"))
        source = design_sources.link(self.root, origin, local=True)
        key = f"team/{source}/screen.png"
        self.assertFalse(design_sources.sync(self.root, source)[source]["error"])
        pins = design_changes.snapshot(self.root, [key, "local/account", "team/unknown", key])
        self.assertEqual(pins, {key: 1})
        image.write_bytes(solid_png(8, 8, b"\x11\x22\x33"))
        self.assertFalse(design_sources.sync(self.root, source)[source]["error"])
        index = design_master.directory(self.root) / "index.json"
        published = index.read_bytes()
        # The background writer has not published its in-progress result.
        with design_master.locked(self.root) as (_, in_progress):
            in_progress["screens"][key]["label"] = "아직 게시되지 않은 변경"
            args = [sys.executable, "-c",
                    "import design_changes as d,json,sys; from pathlib import Path; "
                    "print(json.dumps(d.compare(Path(sys.argv[1]), json.loads(sys.argv[2]))))",
                    str(self.root), json.dumps(pins)]
            changes = json.loads(subprocess.check_output(args, cwd=SCRIPTS, timeout=5))
            self.assertEqual(index.read_bytes(), published)
        self.assertEqual(pins, {key: 1})
        row, = changes
        self.assertEqual((row["from_version"], row["to_version"], row["label"]), (1, 2, "screen"))
        change, = row["changes"]
        self.assertEqual((change["kind"], change["state"]), ("state_changed", "source/original"))
        self.assertNotEqual(change["before"]["asset"], change["after"]["asset"])
        self.assertIn("화면 이미지", change["summary"])
        self.assertEqual(row["provenance"]["source"], "팀 원본")
        self.assertEqual(design_changes.compare(self.root, {key: 2}), [])

    def test_states_routes_deletions_and_skipped_intermediate_versions(self):
        original = dict(id="form", title="편집", platform="app", logical_state="editing", trigger="열기",
                        width=390, height=844, status="live", asset="assets/same.png",
                        transitions=[dict(action="저장", to="list"), dict(action="취소", to="list")])
        before = dict(original, id="list", logical_state="list", title="목록", transitions=[])
        after = dict(before, id="summary", logical_state="summary", title="결과")
        revised = dict(original, trigger="항목 선택", transitions=[dict(action="저장", to="summary")])
        with design_master.locked(self.root) as (_, index):
            for state_list, commit in (([original, before], "a"), ([dict(original, title="작업"), before], "b"),
                                       ([revised, after], "c")):
                design_master.version(index, self.key, "계정", state_list,
                                      dict(source="팀 원본", author=commit, date="today", commit=commit), merge=False)
        pins = {self.key: 1}
        expected_pins = deepcopy(pins)
        row, = design_changes.compare(self.root, pins)
        self.assertEqual((row["from_provenance"]["commit"], row["provenance"]["commit"]), ("a", "c"))
        self.assertEqual({c["kind"] for c in row["changes"]},
                         {"state_added", "state_removed", "state_changed", "transition_changed", "transition_removed"})
        edge, = [c for c in row["changes"] if c["kind"] == "transition_changed"]
        self.assertEqual((edge["before"]["to"], edge["after"]["to"]), ("list", "summary"))
        self.assertIn("저장", edge["test_hint"])
        self.assertEqual(expected_pins, pins)
        with design_master.locked(self.root) as (_, index):
            design_master.version(index, self.key, "계정", [], dict(source="팀 원본", author="d", date="today"), merge=False)
        self.assertEqual(design_changes.snapshot(self.root, [self.key]), {})
        row, = design_changes.compare(self.root, {self.key: 3})
        self.assertEqual((row["from_version"], row["to_version"]), (3, 4))
        self.assertEqual(sum(c["kind"] == "state_removed" for c in row["changes"]), 2)

    def test_unknown_master_is_read_only(self):
        self.assertEqual(design_changes.snapshot(self.root, [self.key]), {})
        self.assertEqual(design_changes.compare(self.root, {self.key: 3}), [])
        self.assertEqual(list(self.root.iterdir()), [])
