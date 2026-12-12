import binascii
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_proposal as proposals
from ui_review import digest


def png(shade):
    def chunk(kind, payload):
        return (len(payload).to_bytes(4, "big") + kind + payload +
                binascii.crc32(kind + payload).to_bytes(4, "big"))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, shade]))) + chunk(b"IEND", b""))


class DesignProposalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.staging = self.root / "draft"
        self.staging.mkdir()
        board = self.root / "approved.html"
        board.write_bytes(b"<h1>approved</h1>")
        self.review = dict(path=str(board), revision=digest(board.read_bytes()), design_targets={})
        self.hashes = {}

    def target(self, name, before, after):
        for base, data in ((self.root, before), (self.staging, after)):
            file = base / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        self.review["design_targets"][name] = digest(before)
        self.hashes[name] = digest(after)

    def build(self, run_id="my-run"):
        return proposals.build(self.root, run_id, self.review, self.staging, self.hashes)

    def test_preview_is_actual_diff_and_frozen(self):
        name = "spec/화면.md"
        self.target(name, b"shared\nold\n", b"shared\n<script>alert(1)</script>\n")
        self.target("spec/screen.png", png(1), png(2))
        p = self.build()
        self.assertEqual(self.build(), p)
        self.assertNotEqual(self.build("another-run")["digest"], p["digest"])
        self.assertFalse(p["manual_only"])
        doc = Path(p["path"]).read_text()
        self.assertIn("-old", doc)
        self.assertIn("+&lt;script&gt;", doc)
        self.assertNotIn("<script>", doc)
        self.assertEqual(doc.count("data:image/png;base64,"), 2)
        self.assertEqual((self.root / name).read_bytes(), b"shared\nold\n")
        (self.staging / name).write_text("next draft")
        proposals.apply(self.root, self.review, p)
        proposals.apply(self.root, self.review, p)
        self.assertEqual((self.root / name).read_bytes(), b"shared\n<script>alert(1)</script>\n")
        self.assertEqual((self.root / "spec/screen.png").read_bytes(), png(2))

    def test_integrity_and_conflict_checked_before_first_write(self):
        self.target("a.md", b"old", b"new")
        self.target("b.md", b"old", b"newer")
        p = self.build()
        dest = Path(p["path"]).parent
        for file in (dest/"comparison.html", dest/"before/a.md", dest/"after/b.md", self.root/"approved.html",
                     self.root/"b.md"):
            previous = file.read_bytes()
            file.write_text("changed")
            with self.assertRaises(ValueError):
                proposals.apply(self.root, self.review, p)
            self.assertEqual((self.root / "a.md").read_bytes(), b"old")
            file.write_bytes(previous)
        changed = dict(p, run_id="other")
        with self.assertRaises(ValueError):
            proposals.verify(self.root, self.review, changed)
        endpoint = self.root/"b.md"
        endpoint.unlink()
        endpoint.symlink_to(self.staging/"b.md")
        with self.assertRaises(ValueError):
            proposals.verify(self.root, self.review, p)

    def test_resume_if_interrupted_between_replacements(self):
        self.target("a.md", b"before-a", b"after-a")
        self.target("b.md", b"before-b", b"after-b")
        p = self.build()
        replace = Path.replace
        def interrupt(path, dest):
            if dest == self.root/"b.md":
                raise OSError("interrupted")
            return replace(path, dest)
        with patch.object(Path, "replace", interrupt), self.assertRaises(OSError):
            proposals.apply(self.root, self.review, p)
        self.assertEqual((self.root/"a.md").read_bytes(), b"after-a")
        self.assertEqual((self.root/"b.md").read_bytes(), b"before-b")
        proposals.apply(self.root, self.review, p)
        self.assertEqual((self.root/"b.md").read_bytes(), b"after-b")

    def test_unreadable_image_blocks_batch(self):
        self.target("a.md", b"old", b"new")
        self.target("broken.png", png(0), b"damaged image")
        proposal = self.build()
        self.assertTrue(proposal["manual_only"])
        with self.assertRaisesRegex(ValueError, "수동"):
            proposals.apply(self.root, self.review, proposal)
        self.assertEqual((self.root/"a.md").read_bytes(), b"old")

    def test_pen_uses_desktop_exports_and_fallback_is_manual(self):
        self.target("spec/native.pen", b"old design", b"new design")
        def export(source, directory):
            directory.mkdir(parents=True, exist_ok=True)
            path = directory/"F.png"
            path.write_bytes(png(1 if source.read_bytes() == b"old design" else 2))
            return [dict(id="F", title="로그인", path=path)]
        with patch.object(proposals.design_pen_export, "export_frames", side_effect=export):
            generated = self.build()
        self.assertFalse(generated["manual_only"])
        html = Path(generated["path"]).read_text()
        self.assertIn("로그인", html)
        self.assertEqual(html.count("data:image/png;base64,"), 2)
        with patch.object(proposals.design_pen_export, "export_frames", side_effect=ValueError("Pen unavailable")):
            manual = self.build()
        self.assertTrue(manual["manual_only"])
        self.assertNotEqual(generated["digest"], manual["digest"])
        self.assertIn("before/spec/native.pen", Path(manual["path"]).read_text())
        with self.assertRaisesRegex(ValueError, "수동"):
            proposals.apply(self.root, self.review, manual)
        self.assertEqual((self.root/"spec/native.pen").read_bytes(), b"old design")


if __name__ == "__main__":
    unittest.main()
