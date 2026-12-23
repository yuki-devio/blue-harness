import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import ui_review
import ui_policy


class ReviewSurfaceScopeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        (self.folder / "project.md").write_text("프로젝트의 실제 지원 범위")
        (self.folder / "proposal.html").write_text("<p>계정 복구</p>")
        self.spec = dict(source_files=["project.md"], capture_evidence="fixture", platform_scope={}, states=[])
        self.add_platform("mobile-web")
        self.phone = self.add_state("mobile-web", "default")

    def add_platform(self, platform, applies=True):
        self.spec["platform_scope"][platform] = dict(applies=applies, source="project.md", reason="제품 범위")

    def add_state(self, platform, logical_state):
        state = dict(id=f"{platform}-{logical_state}", screen_id="recover", platform=platform, logical_state=logical_state,
                     title="계정 복구", description="복구 선택", trigger="진입", kind="new", after="proposal.html",
                     viewport=[1280,900] if platform == "desktop-web" else [390,844], regions=[[1,1,20,10]],
                     transitions=[])
        self.spec["states"].append(state)
        return state

    def render(self, mode):
        (self.folder / "screens.json").write_text(json.dumps(self.spec))
        return ui_review.render(self.folder, self.folder, surface_mode=mode)

    def test_default_cli_renders_only_the_affected_surface(self):
        self.add_platform("app", applies=False)
        self.phone["transitions"] = [dict(event="retry", action="다시 시도", to=self.phone["id"])]
        preview = self.render("affected")
        args = [sys.executable, str(SCRIPTS / "ui_review.py"), "--directory", str(self.folder), "--source", str(self.folder)]
        result = json.loads(subprocess.check_output(args))
        self.assertEqual(result["revision"], preview["revision"])
        board = Path(result["path"]).read_text()
        self.assertIn('다시 시도 → <a href="#mobile-web-default">', board)
        self.assertIn('section li a::after', board)
        self.assertNotIn('data-platform="app"', board)
        self.assertNotIn("제안 전용", board)
        self.add_state("app", "default")
        with self.assertRaisesRegex(ValueError, "검토 범위"):
            self.render("affected")

    def test_explicit_full_matrix_matches_prior_board_and_requires_both_coverage_and_routes(self):
        for platform in ("desktop-web", "app"):
            self.add_platform(platform, applies=platform != "app")
            self.add_state(platform, "default")
        self.assertEqual(self.render(None)["revision"], self.render("all")["revision"])
        self.phone["transitions"] = [dict(event="retry", action="재시도", to=self.phone["id"])]
        with self.assertRaisesRegex(ValueError, "각 플랫폼"):
            self.render("all")
        self.spec["states"].pop()
        with self.assertRaises(ValueError):
            self.render("all")

    def test_native_specific_state_and_routes_require_real_destinations_and_exclusion_evidence(self):
        self.add_platform("app")
        app = self.add_state("app", "default")
        permission = self.add_state("app", "permission")
        self.phone["transitions"] = [dict(event="retry", action="복구 재시도", to=self.phone["id"])]
        app["transitions"] = [dict(event="permission", action="기기 인증", to=permission["id"])]
        with self.assertRaisesRegex(ValueError, "해당 상태가 없는 근거"):
            self.render("affected")
        self.spec["platform_exceptions"] = {"recover/permission": {"mobile-web": "네이티브 기기 인증"}}
        result = self.render("affected")
        self.assertEqual(result["state_index"][app["id"]]["targets"], [permission["id"]])
        app["transitions"][0]["to"] = self.phone["id"]
        with self.assertRaisesRegex(ValueError, "같은 플랫폼"):
            self.render("affected")
        app["transitions"].clear()
        del app["screen_id"]
        with self.assertRaisesRegex(ValueError, "screen_id"):
            self.render("affected")

    def test_only_interaction_level_can_omit_external_comparisons(self):
        preview = self.render("affected")
        key = self.phone["id"]
        guide = {"revision": "guide"}
        data = dict(revision=preview["revision"], guide_revision="guide", checks={key: "관찰"}, findings=[],
                    layout={key: dict(hierarchy="순서", geometry="너비", interaction="진입", verdict="ok")},
                    comparisons=[])
        report = dict(status="ok", validation=data)
        for level in (None, "full"):
            with self.assertRaisesRegex(ValueError, "실제 서비스"):
                ui_review.validation(report, dict(preview, review_level=level), guide, self.folder)
        preview["review_level"] = "interaction"
        self.assertEqual(ui_review.validation(report, preview, guide, self.folder)["comparisons"], [])
        data["comparisons"] = [dict(service="reference")]
        with self.assertRaisesRegex(ValueError, "observation"):
            ui_review.validation(report, preview, guide, self.folder)


class StoryboardPolicyTest(unittest.TestCase):
    def test_html_default_and_existing_pattern_skip_are_evidence_based(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = ui_policy.settings(root, root)
            self.assertEqual(config["design_tool"], "html")
            change = dict(level="visual", reason="기존 입력 컴포넌트의 간격 토큰 적용, 행동 유지",
                          screens=["editor"], checks=["같은 화면에서 저장 및 취소 확인"],
                          rule_id=ui_policy.EXISTING_PATTERN_RULE, files=["src/editor.tsx"])
            result = ui_policy.classify(change, config)
            self.assertEqual(result["level"], "visual")
            self.assertEqual(result["approved_rule"], ui_policy.EXISTING_PATTERN_DESCRIPTION)
            self.assertEqual(ui_policy.classify(dict(change, files=[]), config)["level"], "interaction")
            self.assertEqual(ui_policy.classify(dict(change, level="feature"), config)["level"], "feature")
            self.assertEqual(ui_policy.classify(dict(change, rule_id="missing"), config)["level"], "interaction")

    def test_explicit_project_design_and_approval_policy_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / ".blue-harness.json"
            config_path.write_text(json.dumps({"ui_review": {"design_tool": "pen", "preapproved_rules": {}}}))
            policy = ui_policy.settings(root, root)
            self.assertEqual(policy["design_tool"], "pen")
            self.assertEqual(policy["preapproved_rules"], {})
            config_path.write_text(json.dumps({"ui_review": {"figma_file": "https://www.figma.com/design/Ab23/Service"}}))
            self.assertEqual(ui_policy.settings(root, root)["design_tool"], "figma")
