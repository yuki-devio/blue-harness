import argparse
from contextlib import nullcontext, redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Barrier, Lock
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from test_design_approval import solid_png

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import blue
import design_master
import design_pen_export
import ui_pen_canvas
import workflow


class ParallelDesignWorkflowTest(unittest.TestCase):
    def test_issue_review_fans_out_joins_and_gets_one_approval(self):
        self.check_design_workflow("pen")

    def test_figma_issue_section_workers_export_and_get_one_approval(self):
        self.check_design_workflow("figma")

    def check_design_workflow(self, editor):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        project = Path(temp.name).resolve()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        (project / "form.md").write_text("새 상품 등록 PC 웹 화면")
        cfg = {editor + "_runtimes": ["claude", "codex"]}
        if editor == "figma":
            cfg["figma_file"] = "https://www.figma.com/design/Service123/Work"
        else:
            cfg["design_tool"] = "pen"
        (project / ".blue-harness.json").write_text(json.dumps({"ui_review": cfg}))
        states = ["photos", "shipping", "form"]
        tasks = [dict(id=k, task=k, states=[k]) for k in states[:2]]
        spec = dict(design_targets=[], source_files=["form.md"], capture_evidence="제품 지침에 따른 신규 화면",
                    platform_scope={"desktop-web": dict(source="form.md", applies=True, reason="상품 등록 화면")},
                    pen_integration=dict(task="상태 결합", states=["form"]), states=[
                        dict(id=k, screen_id="listing", logical_state=k, platform="desktop-web", title=k, kind="new",
                             description="상품 등록 정보", trigger="판매자 진입", regions=[[10, 20, 30, 10]],
                             viewport=[800, 100], transitions=[]) for k in states])
        if editor == "figma":
            spec["figma_integration"] = spec.pop("pen_integration")
        rendezvous = Barrier(2)
        lock = Lock()
        edited = {}
        leads = []
        reviewed = []

        def model(runtime, cwd, prompt, **opts):
            worker = opts["observer"]["worker"]
            result = dict(status="ok", summary="검토 완료")
            if cwd.parent.name == "workers":
                assignment = json.loads(prompt.splitlines()[-1])["flow"]
                key = assignment["states"][0]
                if key != "form":
                    rendezvous.wait(timeout=5)
                else:
                    self.assertCountEqual(edited, ["photos", "shipping"])
                if editor == "figma":
                    node = spec["figma"]["frames"][key]
                    self.assertIn("node-id=" + node.replace(":", "-"), json.loads(prompt.splitlines()[-1])["frame_urls"][key])
                    (cwd / (key + ".png")).write_bytes(solid_png(800, 100, b"abc"))
                    (cwd / "exports.json").write_text(json.dumps({key: node}))
                with lock:
                    edited[key] = runtime
            elif worker["step"] == "ui-preview":
                leads.append(worker["worker"])
                if editor == "figma":
                    ctx = next(json.loads(x) for x in prompt.splitlines() if x.startswith('{"task":'))
                    target = ctx["figma_target"]
                    self.assertEqual(target["section"], "demo/store#8")
                    spec["figma"] = dict(target, section_id="1:5", frames={key: "2:" + str(i) for i, key in enumerate(states)})
                (cwd / "screens.json").write_text(json.dumps(spec))
                result[editor + "_flows"] = tasks
            else:
                self.assertEqual(worker["step"], "ui-design-review")
                reviewed.append(worker["worker"])
                ctx = next(json.loads(x) for x in prompt.splitlines() if x.startswith('{"task":'))
                result["validation"] = dict(revision=ctx["ui_preview"]["revision"],
                    guide_revision=ctx["style_guide"]["revision"], layout={k:dict(verdict="ok", hierarchy="저장",
                    geometry="360px 한 열", interaction="입력 복구") for k in states},
                    checks={k:"렌더링 확인" for k in states}, findings=[],
                    comparisons=[dict(service="GOV.UK", source="https://design-system.service.gov.uk/components/text-input/",
                                      observation="입력 안내와 주 동작을 같은 구역에 배치")])
            return subprocess.CompletedProcess([], 0, stdout=json.dumps(result).encode())

        def export(canvas, output, *, scales, snapshot):
            self.assertEqual(set(scales), set(edited))
            snapshot.update(json.loads(canvas.read_text()))
            output.mkdir()
            results = []
            for frame in snapshot["children"]:
                frame["children"] = [dict(type="text", id=frame["id"] + "-edited", content=edited[frame["id"]])]
                image = output / (frame["id"] + ".png")
                image.write_bytes(solid_png(frame["width"], frame["height"], b"\x11\x22\x33"))
                results.append(dict(id=frame["id"], path=str(image)))
            return results

        parser = argparse.ArgumentParser()
        workflow.arguments(parser.add_subparsers())
        def call(*args):
            parsed = parser.parse_args(["workflow", *args])
            stdout = StringIO()
            with redirect_stdout(stdout), redirect_stderr(StringIO()):
                self.assertEqual(workflow.command(parsed, project, project, model, blue.settings), 0, stdout.getvalue())
            return json.loads(stdout.getvalue())

        with patch("ui_figma.webbrowser.open") as opened, patch.object(ui_pen_canvas, "available", return_value=True), patch.object(design_pen_export, "opened_document", return_value=nullcontext()), patch.object(design_pen_export, "export_frames", side_effect=export), patch.object(design_master, "queue_projection", return_value={}):
            run = call("start", "ui-review", "--task", "상품 등록 흐름", "--issue-url", "https://github.com/demo/store/issues/8")
            self.assertEqual(run["state"], "waiting", run.get("reason"))
            self.assertEqual(run["current"]["step"], "ui-approval")
            self.assertEqual(edited, {"photos": "claude", "shipping": "codex", "form": "claude"})
            result = call("resume", run["id"], "--approve", "--request-id", run["request_id"], "--answer", "승인")
            self.assertEqual(result["state"], "completed", result.get("reason"))

        if editor == "figma":
            opened.assert_any_call("https://www.figma.com/design/Service123/_?node-id=1-5")
        runtime = project / ".blue-harness/runtime"
        index = runtime / "tasks" / run["id"] / "README.md"
        self.assertEqual(len(leads), 1)
        self.assertEqual(len(reviewed), 1)
        self.assertNotEqual(leads, reviewed)
        for label in (["HTML 비교서", "Pen 캔버스"] if editor == "pen" else ["HTML 비교서"]):
            targets = re.findall(r"\[" + label + r"\]\(([^)]+)\)", index.read_text())
            self.assertEqual(len(targets), 1, label)
            self.assertTrue((index.parent / unquote(targets[0])).is_file())
        self.assertIn("demo/store#8", index.read_text())
        if editor == "figma":
            html = (index.parent / unquote(targets[0])).read_text()
            import design_approval
            path = index.parent / unquote(targets[0])
            accepted = design_approval.read_board(path, design_master.sha(path.read_bytes()), project / "readback")
            self.assertEqual(len({s["figma_url"] for s in accepted}), len(states))
            for node in spec["figma"]["frames"].values():
                self.assertIn("?node-id=" + node.replace(":", "-"), html)
