import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import orca_tabs
import workflow


class HandoffTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.current = "worker"
        self.calls = []
        self.create_count = 0
        self.runs = {}
        self.titles = {"worker":"worker", "original":"lead"}
        self.stale = False
        self.url = "https://github.com/team/app/issues/5"
        self.parser = argparse.ArgumentParser()
        workflow.arguments(self.parser.add_subparsers())
        mock = patch.object(orca_tabs, "command", side_effect=self.orca)
        mock.start()
        self.addCleanup(mock.stop)

    def orca(self, category, action, *args):
        self.calls.append((category, action, args))
        def value(key):
            return args[args.index(key)+1]
        if action == "dispatch-show":
            return {"dispatch":dict(task_id="t4", run_id="r4", id="d4", assignee_handle="worker",
                                    status="dispatched", completed_at="done" if self.stale else None)}
        if action == "show":
            return {"terminal":{"handle":self.current, "connected":True}}
        if action == "create":
            self.create_count += 1
            self.titles["other"] = value("--title")
            return {"terminal":{"handle":"other"}}
        if action == "list":
            return {"terminals":[dict(handle=h,title=t,connected=True,tabId=h) for h,t in self.titles.items()]}
        if action == "run-list":
            return {"runs":list(self.runs.values())}
        if action == "run-create":
            self.assertEqual(self.current, "other")
            self.runs["r5"] = dict(id="r5", coordinator_handle=self.current, objective=value("--objective"))
            return {"run":self.runs["r5"]}
        if action == "run-show":
            return {"run":self.runs[value("--id")]}
        if action == "rename":
            self.titles[value("--terminal")] = value("--title")
            return {}
        if action == "send":
            self.assertEqual(value("--to"), "run:r5")
            return {}
        self.fail(action)

    def cli(self, *args):
        opts = self.parser.parse_args(["workflow", *args])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            workflow.command(opts, self.root, self.root, None, lambda folder: ("codex",{}))
        return json.loads(out.getvalue()) if args[0] != "orca-run" else {}

    def forward(self, text):
        return self.cli("orca-forward","--source-run","r4","--source-task","t4","--source-dispatch","d4",
                        "--label","배송","--request",text,"--issue-url",self.url)

    def test_separate_coordinator_receives_requests_and_keeps_original_worker(self):
        request = "배송 버튼을 고쳐줘. 입력 예시는 $(echo text)"
        handoff = self.forward(request)
        self.assertEqual(handoff["state"], "opened")
        command = next(params for _, action, params in self.calls if action == "create")
        self.assertNotIn(request, command[command.index("--command")+1])
        self.assertEqual(handoff["ticket"], self.forward("배송 요금도 확인해줘")["ticket"])
        self.assertEqual(handoff["ticket"], self.forward(request)["ticket"])
        with self.assertRaisesRegex(ValueError,"새 총괄 탭"):
            self.cli("orca-accept",handoff["ticket"])
        self.current = "other"
        accepted = self.cli("orca-accept",handoff["ticket"])
        self.assertEqual(accepted["requests"],[request,"배송 요금도 확인해줘"])
        self.assertEqual(self.cli("orca-accept",handoff["ticket"])["run"],accepted["run"])
        self.assertEqual(self.titles["other"],"[총괄] #5 배송")
        self.current = "worker"
        self.assertEqual(self.forward("반품도 확인해줘")["delivery"],"sent")
        self.assertEqual(self.forward("반품도 확인해줘")["delivery"],"sent")
        self.assertEqual(self.create_count,1)
        self.assertEqual(sum(a=="send" for _,a,_ in self.calls),1)
        self.assertEqual(sum(a=="run-create" for _,a,_ in self.calls),1)

    def test_stale_worker_and_current_issue(self):
        self.stale = True
        with self.assertRaisesRegex(ValueError,"현재 배정"):
            self.forward("이슈 구현")
        self.stale = False
        self.cli("orca-run","r4","--event","started","--task","작업","--issue-url",self.url)
        with self.assertRaisesRegex(ValueError,"현재 Run"):
            self.forward("이슈 구현")
        self.assertEqual(self.create_count,0)

    def test_existing_coordinator_claims_issue_while_tab_starts(self):
        ticket = self.forward("배송 수정")["ticket"]
        self.runs["r5"] = dict(id="r5", coordinator_handle="existing")
        self.cli("orca-run", "r5", "--event", "started", "--task", "배송", "--issue-url", self.url)
        self.current = "other"
        for _ in range(2):
            result = self.cli("orca-accept", ticket)
            self.assertEqual((result["state"], result["run"]), ("redirected", "r5"))
        self.assertEqual(sum(action == "send" for _, action, _ in self.calls), 1)
        self.assertFalse(any(action == "run-create" for _, action, _ in self.calls))

    def test_lost_create_reply_recovers_one_tab_without_issue(self):
        args = ("orca-forward", "--source-run", "r4", "--source-task", "t4", "--source-dispatch", "d4",
                "--label", "문서", "--request", "문서를 정리해줘")
        def drop_reply(category, action, *params):
            result = self.orca(category, action, *params)
            if action == "create":
                raise ValueError("reply lost")
            return result
        with patch.object(orca_tabs, "command", side_effect=drop_reply), self.assertRaises(ValueError):
            self.cli(*args)
        handoff = self.cli(*args)
        self.assertEqual((handoff["state"], handoff["terminal"], self.create_count), ("opened", "other", 1))
        self.current = "other"
        self.assertEqual(self.cli("orca-accept", handoff["ticket"])["requests"], ["문서를 정리해줘"])
        self.cli("orca-run", "r5", "--event", "completed", "--task", "문서")
        self.assertEqual(self.cli("orca-accept", handoff["ticket"])["state"], "finished")
