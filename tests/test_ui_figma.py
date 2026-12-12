import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_design_approval import solid_png

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"))
import ui_figma


class FigmaExportTest(unittest.TestCase):
    def test_service_file_and_issue_identity(self):
        cfg = {"figma_file": "https://www.figma.com/design/Ab23/서비스?node-id=1-2"}
        target = ui_figma.assignment(cfg, "https://github.com/team/mobile/issues/4", "r1")
        self.assertEqual(target["file"], "https://www.figma.com/design/Ab23")
        self.assertEqual(target["section"], "team/mobile#4")
        self.assertEqual(ui_figma.assignment(cfg, None, "r1")["section"], "run:r1")
        with self.assertRaises(ValueError):
            ui_figma.file_url("https://www.figma.com.example.org/design/Ab23")

    def test_orca_reuses_prepared_nodes_and_checks_export_receipts(self):
        with tempfile.TemporaryDirectory() as tmp, patch("ui_figma.webbrowser.open"):
            folder = Path(tmp).resolve()
            target = dict(file="https://www.figma.com/design/Service", section="team/web#5", run="orca:123", page="이슈 시안")
            drawing = dict(target, section_id="1:1", frames={"login": "2:2"})
            spec = dict(figma=drawing, states=[dict(id="login", viewport=[64, 48])])
            manifest = folder / "screens.json"
            manifest.write_text(json.dumps(spec))
            flows = [dict(id="auth", states=["login"], task="로그인")]
            plan = ui_figma.prepare_orca(folder, target, flows)
            self.assertEqual(ui_figma.prepare_orca(folder, target, flows), plan)
            worker = folder / "workers/auth"
            worker.mkdir(parents=True)
            (worker / "login.png").write_bytes(solid_png(64, 48, b"abc"))
            receipt = worker / "exports.json"
            receipt.write_text('{"login":"2:3"}')
            with self.assertRaisesRegex(ValueError, "배정"):
                ui_figma.finish_orca(folder)
            receipt.write_text('{"login":"2:2"}')
            self.assertEqual(ui_figma.finish_orca(folder)["states"], 1)
            self.assertEqual(json.loads(manifest.read_text())["states"][0]["after"], "workers/auth/login.png")
            drawing["frames"]["login"] = "2:9"
            manifest.write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, "달라졌습니다"):
                ui_figma.finish_orca(folder)
