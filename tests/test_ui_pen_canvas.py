import json
from contextlib import nullcontext
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_design_approval import solid_png

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"))
import design_pen_export
import ui_pen_canvas


class PenCanvasTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()
        self.states = [
            dict(id="cart", kind="existing", title="장바구니", before="cart.png", viewport=[72, 50], pixel_ratio=2),
            dict(id="pay", kind="new", title="결제", viewport=[64, 40]),
        ]
        self.manifest = {"states": self.states}
        (self.folder / "cart.png").write_bytes(solid_png(144, 100, bytes((20, 40, 60))))
        with patch.object(design_pen_export, "opened_document", return_value=nullcontext()) as opened:
            self.canvas = ui_pen_canvas.prepare(self.folder, self.manifest)
            opened.assert_called_once_with(self.canvas, foreground=True)

    def test_desktop_opens_design_in_foreground_and_exports_in_background(self):
        app = "/test/Pen.app"
        with patch.object(design_pen_export, "_desktop", return_value=(app, "mcp")), \
             patch.object(design_pen_export.subprocess, "run") as launch, \
             patch.object(design_pen_export, "_DesktopSession") as bridge:
            for options, flags in [({"foreground": True}, []), ({}, ["-g"])]:
                with design_pen_export.opened_document(self.canvas, **options):
                    bridge.return_value.connect.assert_called_with(self.canvas)
                self.assertEqual(launch.call_args[0][0], ["/usr/bin/open", *flags, "-a", app, str(self.canvas)])

    def test_plan_limit_is_reported_without_retrying(self):
        from queue import Queue
        from unittest.mock import Mock
        session = object.__new__(design_pen_export._DesktopSession)
        session.process = Mock()
        session.serial = 0
        session.responses = Queue()
        session.responses.put({"id": 1, "error": {"message": "The plan usage limit has been reached."}})
        with self.assertRaisesRegex(design_pen_export.PenUsageLimit, "사용 한도"):
            session.require_active(self.canvas, wait=6)
        self.assertEqual(session.serial, 1)

    def test_retry_preserves_edits_and_rejects_changed_baseline(self):
        doc = json.loads(self.canvas.read_bytes())
        self.assertEqual(doc["children"][0]["fill"]["url"], "./cart.png")
        doc["children"][0]["children"].append(dict(type="rectangle", id="button"))
        saved = json.dumps(doc)
        self.canvas.write_text(saved)
        with patch.object(design_pen_export, "opened_document", return_value=nullcontext()):
            self.assertEqual(self.canvas, ui_pen_canvas.prepare(self.folder, self.manifest))
            self.assertEqual(saved, self.canvas.read_text())
            (self.folder / "cart.png").write_bytes(solid_png(144, 100, bytes((80, 100, 120))))
            with self.assertRaisesRegex(ValueError, "다른 화면"):
                ui_pen_canvas.prepare(self.folder, self.manifest)
            self.assertEqual(saved, self.canvas.read_text())

    def test_export_updates_all_frames_after_validation(self):
        def export(source, output, *, scales, snapshot):
            self.assertEqual(source, self.canvas)
            self.assertEqual(scales, {"cart": 2, "pay": 1})
            snapshot.update(json.loads(self.canvas.read_bytes()))
            for frame in snapshot["children"]:
                frame["children"] = [dict(type="rectangle", id=frame["id"] + "-edited")]
            output.mkdir(exist_ok=True)
            files = []
            for state in self.states:
                target = output / (state["id"] + ".png")
                scale = scales[state["id"]]
                width, height = state["viewport"]
                target.write_bytes(solid_png(width * scale, height * scale, b"\x03\x07\xff"))
                files.append(dict(id=state["id"], path=str(target)))
            return files

        with patch.object(design_pen_export, "export_frames", side_effect=export):
            ui_pen_canvas.finish(self.folder, self.canvas, self.manifest)
        self.assertEqual([s["after"] for s in self.states], ["pen-exports/cart.png", "pen-exports/pay.png"])
        saved = json.loads(self.canvas.read_bytes())
        self.assertEqual(saved["children"][1]["children"][0]["id"], "pay-edited")

        def wrong_size(source, output, *, scales, snapshot):
            files = export(source, output, scales=scales, snapshot=snapshot)
            Path(files[1]["path"]).write_bytes(solid_png(12, 16, b"\x00\x00\xff"))
            return files

        for state in self.states:
            state["after"] = "untouched"
        with patch.object(design_pen_export, "export_frames", side_effect=wrong_size):
            with self.assertRaisesRegex(ValueError, "출력 크기"):
                ui_pen_canvas.finish(self.folder, self.canvas, self.manifest)
        self.assertTrue(all(s["after"] == "untouched" for s in self.states))

    def test_edited_image_assets_must_reopen_inside_the_review(self):
        ui_pen_canvas._check_resources(self.folder, {"fill": {"type": "image", "url": "cart.png"}})
        for value in ({"type": "image", "url": "../asset.png"}, {"children": "..."}):
            with self.assertRaises(ValueError):
                ui_pen_canvas._check_resources(self.folder, value)

    def test_canvas_alias_and_duplicate_state_ids_rejected(self):
        with self.assertRaisesRegex(ValueError, "현재 시안"):
            ui_pen_canvas.finish(self.folder, self.folder / "another.pen", self.manifest)
        self.states[1]["id"] = self.states[0]["id"]
        with self.assertRaisesRegex(ValueError, "고유한"):
            ui_pen_canvas.prepare(self.folder, self.manifest)
