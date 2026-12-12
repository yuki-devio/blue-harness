from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import ui_source


def git(folder, *args):
    return subprocess.check_output(["git", "-C", str(folder), *args], stderr=subprocess.PIPE, text=True).strip()


class ProductBaselineTest(unittest.TestCase):
    def test_two_developers_and_unchanged_shared_mockup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            team = root/"team.git"
            git(root, "init", "-q", "--bare", "-b", "main", str(team))
            peer = root/"peer"
            git(root, "clone", "-q", str(team), str(peer))
            git(peer, "config", "user.name", "Developer")
            git(peer, "config", "user.email", "peer@example.invalid")
            (peer/"checkout.html").write_text("결제")
            (peer/"design.md").write_text("결제")
            settings = {"mappings":[dict(screen_id="checkout", code=["checkout.html"], design="design.md")]}
            (peer/".blue-harness.json").write_text(json.dumps({"ui_review":settings}))
            git(peer, "add", ".")
            git(peer, "commit", "-qm", "initial design")
            git(peer, "push", "-qu", "origin", "main")
            me = root/"mine"
            git(root, "clone", "-q", str(team), str(me))
            git(me, "switch", "-qc", "feature")
            (peer/"other.txt").write_text("서버 작업")
            git(peer, "add", ".")
            git(peer, "commit", "-qm", "unrelated")
            git(peer, "push", "-q")
            def check():
                return ui_source.inspect(me, me, me, None, ["checkout"])
            self.assertEqual(check()["team_commit"], git(peer, "rev-parse", "HEAD"))
            (peer/"checkout.html").write_text("쿠폰 적용 · 결제")
            git(peer, "commit", "-qam", "coupon in production")
            git(peer, "push", "-q")
            before = git(me, "rev-parse", "HEAD")
            with self.assertRaisesRegex(ValueError, "checkout.html"):
                check()
            self.assertEqual(git(me, "rev-parse", "HEAD"), before)
            self.assertEqual((me/"checkout.html").read_text(), "결제")
            git(me, "pull", "-q", "--ff-only", "origin", "main")
            result = check()
            self.assertEqual(result["team_commit"], git(peer, "rev-parse", "HEAD"))
            self.assertEqual(result["pending_design"][0]["screen_id"], "checkout")
            with self.assertRaisesRegex(ValueError, "현재 코드"):
                ui_source.check_board(result, {"states":[dict(screen_id="checkout",kind="new")]})
            ui_source.check_board(result, {"states":[dict(screen_id="checkout",kind="existing", before="live.png")]})
            self.assertEqual((me/"design.md").read_text(), "결제")
            git(me, "remote", "set-url", "origin", str(root/"not-a-remote"))
            with self.assertRaisesRegex(ValueError, "기준 브랜치"):
                check()
