import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import workflow


class OrcaPenCommandTest(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.draft = self.root / "draft"
        self.draft.mkdir()
        self.plan = self.draft / "plan.json"
        self.plan.write_text(json.dumps({"pen_flows": [
            dict(id="photo", task="사진 추가", states=["photo"]),
            dict(id="delivery", task="배송 선택", states=["delivery"])
        ]}))
        manifest = dict(source_files=["guide.md"], capture_evidence="style guide", states=[])
        for key in ("photo", "delivery"):
            manifest["states"].append(dict(id=key, title=key, kind="new", screen_id=key,
                                           logical_state="default", platform="desktop-web", viewport=[1000, 600],
                                           description="판매자 입력", trigger="입력", transitions=[], regions=[[1,1,20,20]]))
        (self.draft / "screens.json").write_text(json.dumps(manifest))
        parser = argparse.ArgumentParser()
        workflow.arguments(parser.add_subparsers())
        self.parse = parser.parse_args

    def call(self, action, *args):
        argv = self.parse(["workflow", action, "--directory", str(self.draft), *args])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(workflow.command(argv, self.root, self.root, None, None), 0)
        return json.loads(output.getvalue())

    def test_coordinator_assigns_one_canvas_then_commits_real_exports(self):
        import ui_pen_canvas
        canvas = self.draft / "draft.pen"
        def create(directory, manifest):
            self.assertEqual(directory, self.draft)
            canvas.write_text(json.dumps({"children": [{"type": "image", "url": "./pictures/art.png"}]}))
            (directory / "pictures").mkdir(exist_ok=True)
            (directory / "pictures/art.png").write_bytes(b"asset")
            (directory / "pen-baselines.json").write_text("{}")
            return canvas

        def export(directory, actual_canvas, manifest):
            self.assertEqual(actual_canvas, canvas)
            for state in manifest["states"]:
                state["after"] = f"exports/{state['id']}.png"
                (directory / "exports").mkdir(exist_ok=True)
                (directory / state["after"]).write_bytes(b"exported")

        with patch.object(ui_pen_canvas, "prepare", side_effect=create), patch.object(ui_pen_canvas, "finish", side_effect=export):
            assigned = self.call("ui-pen-prepare", "--plan", str(self.plan))
            self.assertEqual(assigned["canvas"], str(canvas))
            self.assertEqual([f["id"] for f in assigned["flows"]], ["photo", "delivery"])
            self.assertEqual(self.call("ui-pen-prepare", "--plan", str(self.plan)), assigned)
            self.assertEqual(self.call("ui-pen-finish")["states"], 2)
            self.assertEqual(self.call("ui-pen-finish")["states"], 2)
            spec = json.loads((self.draft / "screens.json").read_text())
            self.assertEqual(spec["states"][0]["after"], "exports/photo.png")
            import ui_pen_orca
            archive = self.root / "archive"
            archive.mkdir()
            self.assertEqual(ui_pen_orca.archive(self.draft, archive), str(archive / "pen/draft.pen"))
            self.assertEqual((archive / "pen/exports/photo.png").read_bytes(), b"exported")
            self.assertEqual((archive / "pen/pictures/art.png").read_bytes(), b"asset")
            (self.draft / "exports/photo.png").write_bytes(b"another revision")
            with self.assertRaisesRegex(ValueError, "변경"):
                ui_pen_orca.archive(self.draft, archive)
            self.assertEqual((archive / "pen/exports/photo.png").read_bytes(), b"exported")
            spec["states"][0]["title"] = "다른 작업"
            (self.draft / "screens.json").write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, "변경"):
                self.call("ui-pen-finish")
