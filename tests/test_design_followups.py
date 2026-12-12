from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]/"plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import design_followups
import design_schedule
import team_design
import ui_review
import workflow


class FollowupsTest(unittest.TestCase):
    def test_closed_feature_followup_on_separate_clone_and_daily_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "mine"
            peer = base / "peer"
            def git(folder, *args):
                return subprocess.check_output(["git", "-C", str(folder), *args], stderr=subprocess.PIPE, text=True)
            remote = base / "remote.git"
            git(base, "init", "-q", "--bare", "-b", "main", str(remote))
            git(base, "clone", "-q", str(remote), str(peer))
            git(peer, "config", "user.name", "Designer")
            git(peer, "config", "user.email", "designer@example.invalid")
            name = "checkout.pen"
            def update(button):
                (peer/name).write_text(json.dumps({"children": [button] if button else []}, sort_keys=True))
                git(peer, "add", name)
                git(peer, "commit", "-qm", "design update")
                git(peer, "push", "-q", "origin", "main")
            update(None)
            git(base, "clone", "-q", str(remote), str(root))
            db = workflow.database(root)
            self.addCleanup(db.close)
            board = root/".blue-harness/runtime/ui-reviews/20/v1/comparison.html"
            board.parent.mkdir(parents=True)
            board.write_text("버튼 색 변경 승인")
            revision = ui_review.digest(board.read_bytes())
            db.execute("INSERT INTO ui_reviews VALUES(?,?,?,?,?)", ("20","v1",revision,"20/v1/comparison.html","승인"))
            targets = {name: ui_review.digest((root/name).read_bytes())}
            spec = {name: dict(anchor="pay", prerequisite="#10 결제 버튼 추가", change="#20 파란색", prior_issue="#10")}
            team_design.record_scope(root,db,"20",revision,targets,team_design.scope(root,targets,spec,""),"#20")
            read = lambda: design_followups.rows(db)[0]
            self.assertEqual(read()["change"], "#20 파란색")
            with self.assertRaisesRegex(ValueError, "선행 시안 대기"):
                team_design.stage(root,db,"20",revision,[name])
            override = team_design.stage(root,db,"20",revision,[name],include_prior="#10과 #20 함께 담당")
            self.assertIn("선행 변경까지 포함", override["review"]["scope_notes"][name])
            old = (root/name).read_bytes()
            update(dict(id="pay", fill="gray"))
            # The scheduled reader uses a separate process and the user's checkout stays unchanged.
            args = design_schedule.prepare(root)
            subprocess.run(args, check=True, capture_output=True)
            self.assertEqual((root/name).read_bytes(), old)
            self.assertEqual(read()["status"], "내 변경 반영 가능")
            with self.assertRaisesRegex(ValueError, "선행 요소 등록만"):
                design_followups.finish(root,db,"20",revision,name,read()["observed"]["sha256"],"버튼만 있음")
            git(root, "pull", "-q", "--ff-only")
            stage = team_design.stage(root,db,"20",revision,[name])
            self.assertIn("이번 변경만",stage["review"]["scope_notes"][name])
            blue = json.dumps({"children":[dict(id="pay",fill="blue")]}, sort_keys=True).encode()
            digest = ui_review.digest(blue)
            proposal = dict(digest="reviewed-diff", targets={name:dict(before=read()["observed"]["sha256"],after=digest)})
            team_design.save(db,"20",revision,"팀 PR 인계 대기",dict(proposal=proposal,note="파란색 확인",reviewer="dev"))
            self.assertEqual(len(design_followups.refresh(root,db)),1)
            update(dict(id="pay", fill="blue"))
            subprocess.run(args, check=True, capture_output=True)
            self.assertEqual(design_followups.rows(db),[])
            closed, = design_followups.rows(db,True)
            self.assertEqual((closed["status"],closed["receipt"]["sha256"]),("팀 시안 반영 확인",digest))
