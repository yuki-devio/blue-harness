import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_approval
import ui_review


def solid_png(width, height, rgb):
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload +
                struct.pack(">I", zlib.crc32(kind + payload)))
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress((b"\0" + rgb * width) * height)) + chunk(b"IEND", b""))


def first_pixel(data):
    compressed = bytearray()
    pos = 8
    while pos < len(data):
        length = int.from_bytes(data[pos:pos+4], "big")
        if data[pos+4:pos+8] == b"IDAT":
            compressed.extend(data[pos+8:pos+8+length])
        pos += length + 12
    # The PNG predictor has zero-valued neighbors at the upper left.
    return zlib.decompress(compressed)[1:4]


class DesignApprovalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.assets = self.root / "master/assets"
        (self.root / "project.md").write_text("프로젝트 플랫폼 근거")
        self.spec = dict(source_files=["project.md"], capture_evidence="test", platform_scope={}, states=[])
        for platform, width in (("desktop-web", 960), ("mobile-web", 390), ("app", 393)):
            self.spec["platform_scope"][platform] = dict(applies=platform != "app", source="project.md", reason="test")
            filename = f"{platform}.png"
            (self.root / filename).write_bytes(solid_png(width, 80, b"\x30\x40\x50"))
            state = dict(id=platform, screen_id="editor", logical_state="invalid", platform=platform, kind="new",
                         title="입력 & 오류", trigger="빈 값으로 저장", description="입력란에 오류",
                         viewport=[width,80], after=filename, regions=[[1,1,20,10]],
                         transitions=[dict(event="retry", action="검토 → 다시 저장", to=platform)])
            self.spec["states"].append(state)

    def render(self):
        (self.root / "screens.json").write_text(json.dumps(self.spec))
        return ui_review.render(self.root, self.root, require_all_surfaces=True)

    def test_board_preserves_original_pixels_states_and_links_and_checks_sha(self):
        board = self.render()
        path = Path(board["path"])
        records = design_approval.read_board(path, board["revision"], self.assets)
        self.assertEqual(len(records), 3)
        for record, source in zip(records, self.spec["states"]):
            actual = (self.root / "master" / record["asset"]).read_bytes()
            self.assertEqual(actual, (self.root / source["after"]).read_bytes())
            self.assertEqual(record, dict(id=source["id"], screen_id="editor", logical_state="invalid",
                                          platform=source["platform"], status="proposal" if source["platform"] == "app" else "live",
                                          title="입력 & 오류", trigger="빈 값으로 저장", width=source["viewport"][0], height=80,
                                          asset=f"assets/{hashlib.sha256(actual).hexdigest()}.png",
                                          transitions=[dict(action="검토 → 다시 저장", to=source["id"])]))
        path.write_text(path.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            design_approval.read_board(path, board["revision"], self.assets)

    def test_legacy_leaves_assets_untouched(self):
        board = self.root / "old.html"
        board.write_text('<section id="old"><h2>기존 시안</h2></section>')
        revision = hashlib.sha256(board.read_bytes()).hexdigest()
        self.assertEqual(design_approval.read_board(board, revision, self.assets), [])
        self.assertFalse(self.assets.exists())

    @unittest.skipUnless(design_approval.chrome_binary(), "Chrome/Chromium 브라우저 필요")
    def test_srcdoc_renders_actual_responsive_proposal_without_comparison_overlays(self):
        self.spec["states"][1].update(after="mobile.html", regions=[[0,0,100,100]])
        (self.root / "mobile.html").write_text(
            '<!doctype html><style>body{background:#a00}@media (max-width:390px){body{background:#00ff00}}</style>')
        board = self.render()
        records = design_approval.read_board(Path(board["path"]), board["revision"], self.assets)
        data = (self.root / "master" / records[1]["asset"]).read_bytes()
        self.assertEqual(struct.unpack(">II", data[16:24]), (390,80))
        self.assertEqual(first_pixel(data), b"\x00\xff\x00")
        with patch.object(design_approval, "chrome_binary", return_value=None):
            with self.assertRaisesRegex(ValueError, "BLUE_HARNESS_CHROME"):
                design_approval.read_board(Path(board["path"]), board["revision"], self.assets)
