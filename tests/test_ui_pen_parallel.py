import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"))
import ui_pen_canvas
import ui_pen_parallel


class ParallelDesignTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()
        self.manifest = dict(states=[dict(id=i) for i in ["photo", "shipping", "combined"]],
                             pen_integration=dict(task="결합 동작 확인", states=["combined"]))
        (self.directory / "screens.json").write_text(json.dumps(self.manifest))
        self.flows = [dict(id=i, states=[i], task=i) for i in ["photo", "shipping"]]

    def execute(self, fail=False):
        complete = []
        events = []
        concurrent = Barrier(2)
        def invoke(runtime, cwd, prompt, **options):
            flow = json.loads(prompt.splitlines()[-1])["flow"]["id"]
            if flow == "integration":
                self.assertCountEqual(complete, ["photo","shipping"])
            else:
                concurrent.wait(timeout=4)
            complete.append(flow)
            status = "decision" if fail and flow == "shipping" else "ok"
            result = dict(status=status, summary=flow, question="배송 확정?")
            return subprocess.CompletedProcess([], 0, stdout=json.dumps(result).encode())
        with patch.object(ui_pen_canvas, "prepare", return_value=self.directory / "draft.pen"), patch.object(ui_pen_canvas, "finish") as finish:
            outcome = ui_pen_parallel.design(self.directory, dict(style_guide={}, source_directory="source"), self.flows,
                      invoke, "codex", ["claude","codex"], dict(worker=dict(worker="lead")),
                      lambda worker, state, detail: events.append((worker,state)), {})
            self.assertEqual(finish.call_count, 0 if fail else 1)
        return outcome, events, complete

    def test_parallel_flows_then_dependent_join(self):
        result, events, _ = self.execute()
        self.assertEqual(result["status"], "ok")
        children = [e["runtime"] for e, state in events if state == "오케스트레이터 배정"]
        self.assertEqual(children, ["claude", "codex", "codex"])

    def test_decision_skips_export_and_integration(self):
        result, _, complete = self.execute(fail=True)
        self.assertEqual(result["question"], "배송 확정?")
        self.assertNotIn("integration", complete)

    def test_overlapping_and_unassigned_frames_are_rejected(self):
        self.flows[1]["states"].append("photo")
        with self.assertRaises(ValueError):
            ui_pen_parallel.load_plan(self.directory, self.flows)
        self.flows[1]["states"] = ["combined"]
        with self.assertRaises(ValueError):
            ui_pen_parallel.load_plan(self.directory, self.flows)
