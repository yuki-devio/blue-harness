import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import argparse
import orca_tabs
import workflow


class OrcaTabTest(unittest.TestCase):
    def setUp(self):
        self.dispatch = dict(id="dispatch", run_id="run", task_id="task", assignee_handle="work", status="dispatched")
        self.terminals = [dict(handle=h, tabId=h, connected=True, title="Codex") for h in ("lead", "work")]
        self.writes = []
        def call(*args):
            if args[:2] == ("orchestration", "run-show"):
                return {"run": dict(id="run", coordinator_handle="lead")}
            if args[:2] == ("orchestration", "dispatch-show"):
                return {"dispatch": self.dispatch}
            if args[:2] == ("terminal", "list"):
                return {"terminals": self.terminals}
            self.assertEqual(args[:3], ("terminal", "rename", "--terminal"))
            self.writes.append((args[3], args[5]))
            next(t for t in self.terminals if t["handle"] == args[3])["title"] = args[5]
            return {}
        mock = patch.object(orca_tabs, "command", side_effect=call)
        self.calls = mock.start()
        self.addCleanup(mock.stop)

    def test_start_rebind_and_dispatch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            parser = argparse.ArgumentParser()
            workflow.arguments(parser.add_subparsers())
            def event(*args):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(workflow.command(parser.parse_args(["workflow", *args]), root, root, None, None), 0)
            start = ["orca-run", "run", "--event", "started", "--task", "긴 요청", "--issue-url",
                     "https://github.com/test/shop/issues/6", "--tab-label", "상품 등록"]
            event(*start)
            event(*start)
            worker = ["announce", "implementation", "--step", "review", "--run-id", "run", "--dispatch",
                      "dispatch", "--runtime", "codex", "--orca-task-id", "task", "--tab-label", "결제 검토"]
            event(*worker, "--event", "started")
            n = self.calls.call_count
            event(*worker, "--event", "completed")
            self.assertEqual(self.calls.call_count, n)
            self.assertEqual(self.writes, [("lead", "[총괄] #6 상품 등록"), ("work", "[리뷰] #6 결제 검토")])

    def test_stale_or_shared_tab_is_untouched(self):
        def rename():
            with contextlib.redirect_stderr(io.StringIO()):
                return orca_tabs.apply("run", "사진", task_id="task", dispatch_id="dispatch", role="ui-ux")
        self.dispatch["id"] = "replacement"
        self.assertIsNone(rename())
        self.dispatch["id"] = "dispatch"
        self.terminals[1]["tabId"] = self.terminals[0]["tabId"]
        self.assertIsNone(rename())
        self.assertFalse(self.writes)
