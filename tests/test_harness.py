import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "blue-harness"
CLI = PLUGIN / "scripts" / "blue.py"


class HarnessTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "example project"
        self.root.mkdir()
        self.subdir = self.root / "src"
        self.subdir.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        bin_dir = Path(temp.name) / "bin"
        bin_dir.mkdir()
        for name in ("claude", "codex"):
            stub = bin_dir / name
            stub.write_text(
                "#!/usr/bin/env python3\n"
                "import os, sys, json\n"
                "print(json.dumps([os.path.basename(sys.argv[0]), sys.argv[1:], "
                "sys.stdin.read(), os.getcwd()]))\n"
                "sys.exit(int(os.environ.get('TEST_EXIT', 0)))\n"
            )
            stub.chmod(0o755)
        self.env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"]}
        self.env.pop("BLUE_HARNESS_CHILD", None)

    def invoke(self, *args, task="", check=True):
        return subprocess.run([sys.executable, str(CLI), *args], cwd=self.subdir,
                              env=self.env, text=True, input=task, capture_output=True, check=check)

    def configure(self, primary, **agents):
        (self.root / ".blue-harness.json").write_text(json.dumps(dict(primary=primary, agents=agents)))

    def test_git_add_excludes_local_state_with_or_without_init(self):
        self.invoke("workflow", "notify", "off")
        state = self.root / ".blue-harness"
        db = state / "runtime/workflows.sqlite3"
        self.assertTrue(db.is_file())
        subprocess.run(["git", "check-ignore", "-q", str(db)], cwd=self.root, check=True)
        ignore = state / ".gitignore"
        ignore.write_bytes(b"/team-local.txt")
        self.invoke("init", "--scan-only", str(self.root))
        updated = ignore.read_bytes()
        self.assertTrue(updated.startswith(b"/team-local.txt\n"))
        self.invoke("init", "--scan-only", str(self.root))
        self.assertEqual(ignore.read_bytes(), updated)
        for name in ("runtime/example.md", ".workspace-index-test.tmp", "team-local.txt", "rules.json"):
            (state / name).write_text("{}")
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        staged = subprocess.check_output(["git", "ls-files"], cwd=self.root, text=True).splitlines()
        self.assertEqual(staged, [".blue-harness/.gitignore", ".blue-harness/rules.json"])

    def test_init_rejects_symlink_ignore_before_writing_index(self):
        state = self.root / ".blue-harness"
        state.mkdir()
        target = self.root / "existing"
        target.write_text("original\n")
        (state / ".gitignore").symlink_to(target)
        self.assertNotEqual(self.invoke("init", "--scan-only", str(self.root), check=False).returncode, 0)
        self.assertEqual(target.read_text(), "original\n")
        self.assertFalse((state / "workspace.json").exists())

    def test_configure_and_use_project_rules(self):
        def change(scope, name, patch, check=True):
            args = ["rules", "set", "--scope", scope]
            if name:
                args.extend(["--name", name])
            return self.invoke(*args, task=json.dumps(patch), check=check)

        change("common", None, {"instructions": ["공통 기준"]})
        change("roles", "reviewer", {"template": "검토 요약"})
        change("skills", "code-review", {"instructions": ["줄 번호를 포함"]})
        cfg = self.root / ".blue-harness/rules.json"
        saved = cfg.read_bytes()
        for scope, name, patch in [("roles", "missing", {"instructions": ["x"]}),
                                   ("roles", "reviewer", {"instructions": "x"}),
                                   ("steps", "implementation/oops", {"template": "x"}),
                                   ("steps", "implementation/review", {"template_file": "../outside"})]:
            self.assertNotEqual(change(scope, name, patch, check=False).returncode, 0)
            self.assertEqual(cfg.read_bytes(), saved)
        self.invoke("rules", "validate")
        view = json.loads(self.invoke("rules", "show", "--role", "reviewer", "--skill", "code-review").stdout)
        self.assertEqual(view["template"], "검토 요약")
        self.assertEqual(view["instructions"], ["공통 기준", "줄 번호를 포함"])
        actual = json.loads(self.invoke("run", "reviewer", "--skill", "code-review", "--task", "리뷰").stdout)
        self.assertIn("project_rules=" + json.dumps(view, ensure_ascii=False), actual[2])
        change("roles", "reviewer", {"template": None})
        self.assertNotIn("roles", json.loads(cfg.read_text()))
        self.assertIn("skills", json.loads(cfg.read_text()))

    def test_primary_and_overrides(self):
        self.assertEqual(json.loads(self.invoke("start").stdout)[0], "claude")
        self.configure("codex", planner="claude")
        self.assertEqual(json.loads(self.invoke("start").stdout)[0], "codex")
        self.assertEqual(json.loads(self.invoke("start", "--runtime", "claude").stdout)[0], "claude")
        self.assertEqual(self.invoke("resolve", "reviewer").stdout.strip(), "codex")
        self.assertEqual(self.invoke("resolve", "reviewer", "--host", "claude").stdout.strip(), "claude")
        self.assertEqual(self.invoke("resolve", "planner", "--host", "codex").stdout.strip(), "claude")
        self.assertEqual(self.invoke("resolve", "planner", "--runtime", "codex").stdout.strip(), "codex")

    def test_role_handoff(self):
        task = "빈 입력과 $(echo example) 처리 확인\n둘째 줄"
        for runtime in ("claude", "codex"):
            for role in ("planner", "implementer", "reviewer"):
                with self.subTest(runtime=runtime, role=role):
                    self.configure("claude", **{role: runtime})
                    cmd, args, prompt, cwd = json.loads(self.invoke("run", role, task=task).stdout)
                    self.assertEqual((cmd, cwd), (runtime, str(self.root)))
                    self.assertIn(task, prompt)
                    self.assertIn((PLUGIN / "AGENTS.md").read_text(), prompt)
                    self.assertIn((PLUGIN / "agents" / (role + ".md")).read_text().split("---\n", 2)[2].strip(), prompt)
                    if runtime == "codex":
                        mode = "workspace-write" if role == "implementer" else "read-only"
                        self.assertEqual(args, ["exec", "--sandbox", mode, "-"])
                    else:
                        self.assertIn("-p", args)
                        self.assertEqual("plan" in args, role != "implementer")

    def test_single_role_journal_preserves_stdout_and_exit_status(self):
        self.configure("codex")
        self.env["TEST_EXIT"] = "7"
        result = self.invoke("run", "reviewer", "--skill", "code-review", task="리뷰", check=False)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(json.loads(result.stdout)[0], "codex")
        journal = self.invoke("workflow", "journal").stdout
        self.assertIn("role:", journal)
        self.assertIn("리뷰 에이전트 (reviewer) · 변경분 리뷰 스킬 (code-review) · Codex", journal)
        self.assertIn("종료 코드 7", journal)

    def test_headless_worker_hooks_join_original_role_run(self):
        self.configure("codex")
        stub = Path(self.env["PATH"].split(os.pathsep)[0]) / "codex"
        stub.write_text("#!/usr/bin/env python3\nimport os, sys, json, subprocess\n"
                        "sys.stdin.read()\n"
                        "event = dict(hook_event_name='PreToolUse', session_id='worker-session', "
                        "turn_id='1', cwd=os.getcwd(), tool_name='Bash', tool_input={'command':'git diff'})\n"
                        "subprocess.run([sys.executable, os.environ['TEST_HOOK']], input=json.dumps(event), "
                        "text=True, check=True)\nprint('reviewed')\n")
        self.env["TEST_HOOK"] = str(PLUGIN / "scripts/worker_hook.py")
        result = self.invoke("run", "reviewer", "--task", "정책 변경 검토")
        self.assertEqual(result.stdout.strip(), "reviewed")
        journal = self.invoke("workflow", "journal").stdout
        self.assertIn("기본 워크트리 " + str(self.root), journal)
        self.assertLess(journal.index("정책 변경 검토"), journal.index("Git 변경·이력 확인"))
        self.assertLess(journal.index("Git 변경·이력 확인"), journal.index("종료 코드 0"))
        self.assertNotIn("네이티브 서브에이전트", journal)

    def test_failures(self):
        self.env["TEST_EXIT"] = "7"
        self.assertEqual(self.invoke("run", "reviewer", "--task", "review", check=False).returncode, 7)
        self.env["BLUE_HARNESS_CHILD"] = "1"
        self.assertIn("직접 수행", self.invoke("run", "planner", task="plan", check=False).stderr)
        self.configure("codex", reviewer="typo")
        self.assertNotEqual(self.invoke("resolve", "reviewer", check=False).returncode, 0)

    def test_register_upgrades_only_exact_previous_rubric(self):
        self.invoke("register-codex")
        target = self.root / ".codex/agents/blue_reviewer.toml"
        new = target.read_text()
        before, field = new.split("developer_instructions = ")
        old_body = json.loads(field).split("\n\n## 기본 평가 기준과 보고 형식")[0]
        target.write_text(before + "developer_instructions = " + json.dumps(old_body, ensure_ascii=False) + "\n")
        self.assertIn("갱신 1개", self.invoke("register-codex").stdout)
        self.assertEqual(target.read_text(), new)

    def test_register_preserves_existing(self):
        self.invoke("register-codex")
        agents = self.root / ".codex" / "agents"
        self.assertEqual({p.stem for p in agents.glob("*.toml")},
                         {"blue_" + path.stem for path in (PLUGIN / "agents").glob("*.md")})
        self.assertIn("신규 0개", self.invoke("register-codex").stdout)
        (agents / "blue_planner.toml").unlink()
        edited = agents / "blue_reviewer.toml"
        edited.write_text("custom content")
        self.assertNotEqual(self.invoke("register-codex", check=False).returncode, 0)
        self.assertFalse((agents / "blue_planner.toml").exists())
        self.assertEqual(edited.read_text(), "custom content")

    def test_project_style_guides_keep_developer_choices_and_scoped_sources(self):
        for name, color in (("web", "navy"), ("mobile", "teal")):
            folder = self.root / name
            folder.mkdir()
            (folder / "package.json").write_text('{"dependencies":{"react":"*"}}')
            (folder / "theme.css").write_text(".button { color: " + color + "; padding: 12px }")
        def guides():
            index = json.loads(self.invoke("init", "--scan-only", str(self.root)).stdout)
            return {p["path"]: self.root / p["style_guide"] for p in index["projects"] if "style_guide" in p}
        files = guides()
        guide = files["web"]
        web_reference = guide.with_name("reference.md")
        self.assertIn("navy", web_reference.read_text())
        self.assertNotIn("teal", web_reference.read_text())
        self.assertNotEqual(guide, files["mobile"])
        guide.write_text("밀집 테이블 버튼은 작은 변형 사용")
        (self.root / "web/theme.css").write_text(".button { padding: 16px }")
        self.assertEqual(guide, guides()["web"])
        self.assertIn("16px", web_reference.read_text())
        self.assertNotIn("navy", web_reference.read_text())
        self.assertEqual(guide.read_text(), "밀집 테이블 버튼은 작은 변형 사용")
        web_reference.write_text("프로젝트 토큰 navy\n## 화면 설계와 검증 기준\n예전 플러그인 기본값")
        brief = json.loads(self.invoke("workflow", "brief", "ui-review", "--step", "ui-design-review",
                                       "--project", "web").stdout)["style_guide"]
        self.assertIn("프로젝트 토큰 navy", brief["reference.md"])
        self.assertIn("원본 우선순위와 행동 배치", brief["reference.md"])
        self.assertNotIn("예전 플러그인 기본값", brief["reference.md"])
        self.assertEqual(brief["guide.md"], guide.read_text())

    def test_multi_project_workspace(self):
        # The umbrella directory is not a Git repo, and its project names do not encode roles.
        umbrella = self.root.parent / "product suite"
        docs = umbrella / "group" / "atlas"
        api = umbrella / "kit" / "alpha"
        web = umbrella / "kit" / "beta"
        for path in (docs, api, web):
            path.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(api)], check=True)
        (docs / "README.md").write_text("# Atlas\n결제 서비스의 기획과 정책 원본을 관리한다.")
        (docs / "terms.md").write_text("# 환불 정책\n구매 후 7일")
        (api / "pyproject.toml").write_text('[project]\ndependencies = ["fastapi"]')
        (api / "reference.md").write_text("# 환불 정책\nAtlas의 원본을 참고한다.")
        (web / "checkout.md").write_text("# 결제 인수 조건")
        (web / "package.json").write_text('{"dependencies":{"react":"*"}}')
        vendored = api / "node_modules" / "unused"
        vendored.mkdir(parents=True)
        (vendored / "package.json").write_text("{}")
        (web / "linked").symlink_to(self.root, target_is_directory=True)
        self.subdir = umbrella
        result = json.loads(self.invoke("init", "--scan-only").stdout)
        projects = {item["path"]: item for item in result["projects"]}
        self.assertEqual(set(projects), {"group/atlas", "kit/alpha", "kit/beta"})
        self.assertIn("기획", projects["group/atlas"]["description"])
        self.assertIn("frontend", projects["kit/beta"]["roles"])
        self.assertIn("backend", projects["kit/alpha"]["roles"])
        self.assertEqual(len(result["policy_candidates"]), 2)
        self.subdir = api
        blocked = self.invoke("run", "policy", "--topic", "환불", task="14일로 수정", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("group/atlas/terms.md", blocked.stderr)
        self.assertIn("kit/alpha/reference.md", blocked.stderr)
        mapping = {"projects": {"group/atlas": {"roles": ["정책 원본 관리"]}},
                   "policies": {"환불": {"project": "group/atlas", "source": "group/atlas/terms.md",
                                      "related": {"acceptance": ["kit/beta/checkout.md"]}}}}
        state = umbrella / ".blue-harness"
        bindings = state / "ownership.json"
        bindings.write_text(json.dumps(mapping, ensure_ascii=False))
        self.invoke("init", "--scan-only", str(umbrella))
        self.assertEqual(json.loads(bindings.read_text()), mapping)
        index = json.loads((state / "workspace.json").read_text())
        self.assertEqual(index["projects"][0]["roles"], ["정책 원본 관리"])
        (umbrella / ".blue-harness.json").write_text('{"agents":{"policy":"codex"}}')
        args = ("run", "policy", "--topic", "환불", "--host", "claude")
        cmd, flags, prompt, cwd = json.loads(self.invoke(*args, task="14일로 수정").stdout)
        self.assertEqual((cmd, cwd), ("codex", str(docs)))
        self.assertIn("workspace-write", flags)
        self.assertIn("--skip-git-repo-check", flags)
        self.assertIn("terms.md", prompt)
        self.assertIn("kit/beta/checkout.md", prompt)
        self.assertIn("14일로 수정", prompt)
        cmd, flags, _, cwd = json.loads(self.invoke(*args, "--runtime", "claude", task="검증").stdout)
        self.assertEqual((cmd, cwd), ("claude", str(docs)))
        self.assertNotIn("plan", flags)
        self.assertEqual(json.loads(self.invoke("policy-target", "--topic", "환불").stdout)["source"],
                         str(docs / "terms.md"))
        old_index = (state / "workspace.json").read_bytes()
        (docs / "terms.md").rename(docs / "moved.md")
        self.assertNotEqual(self.invoke("init", "--scan-only", str(umbrella), check=False).returncode, 0)
        self.assertEqual((state / "workspace.json").read_bytes(), old_index)
        self.assertNotEqual(self.invoke(*args, task="검증", check=False).returncode, 0)
        for invalid in ("../example project/README.md", "kit/alpha/reference.md", str(api / "reference.md")):
            mapping["policies"]["환불"]["source"] = invalid
            bindings.write_text(json.dumps(mapping))
            self.assertNotEqual(self.invoke(*args, task="검증", check=False).returncode, 0)
        self.assertFalse((api / ".blue-harness").exists())

    def test_local_document_conventions_reach_policy_agent(self):
        # The same topic maps to a combined text handbook in one team and a JSON key in another.
        for team, filename, label, usage, locator in (
            ("north", "agreement.txt", "운영약정", "한 문서에서 조항 번호로 변경 이력을 관리", "제3조"),
            ("south", "contract.json", "서비스 계약", "JSON 키에 규칙을 저장하고 이슈 본문에서 작업 관리", "returns.days"),
        ):
            with self.subTest(team=team):
                base = self.root.parent / team
                base.mkdir()
                file = base / filename
                file.write_text('{"returns":{"days":7}}' if filename.endswith("json") else "제3조: 7일")
                self.subdir = base
                self.invoke("init", "--scan-only")
                state = base / ".blue-harness"
                documents = {label: {"usage": usage, "examples": [filename]},
                             "작업 이슈": {"usage": "이슈 체크리스트 사용", "examples": []}}
                config = {"projects": {".": {"documents": documents}},
                          "policies": {"환불": {"project": ".", "source": filename, "locator": locator,
                                              "related": {label: [filename]}}}}
                (state / "ownership.json").write_text(json.dumps(config, ensure_ascii=False))
                self.invoke("init", "--scan-only")
                mapped = json.loads(self.invoke("policy-target", "--topic", "환불").stdout)
                self.assertEqual(mapped["documents"], documents)
                self.assertEqual(mapped["source"], str(file))
                _, _, prompt, cwd = json.loads(self.invoke("run", "policy", "--topic", "환불",
                                                          task="기간을 14일로").stdout)
                self.assertEqual(cwd, str(base))
                for expected in (usage, label, filename, locator, "환불"):
                    self.assertIn(expected, prompt)
                self.assertEqual({p.name for p in base.iterdir()}, {filename, ".blue-harness"})

    def test_linked_worktree_is_not_a_second_project(self):
        subprocess.run(["git", "-c", "user.name=Harness", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "fixture"],
                       cwd=self.root, check=True)
        linked = self.root.parent / "issue 7"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(linked)], cwd=self.root, check=True)
        (linked / "copy-policy.md").write_text("# 환불 정책")
        result = json.loads(self.invoke("init", "--scan-only", str(self.root.parent)).stdout)
        self.assertIn("issue 7", result["linked_worktrees"])
        self.assertNotIn("issue 7", [item["path"] for item in result["projects"]])
        self.assertFalse(any(item["source"].startswith("issue 7/") for item in result["policy_candidates"]))

    def test_flutter_platforms_and_independent_packages(self):
        suite = self.root.parent / "mobile suite"
        app = suite / "client"
        package = app / "packages" / "tokens"
        dart = suite / "indexer"
        for folder in (app / "android" / "app", app / "linux" / "runner",
                       app / "lib", package, dart):
            folder.mkdir(parents=True)
        pubspec = "name: sample\ndependencies:\n  flutter:\n    sdk: flutter # SDK\n"
        (app / "pubspec.yaml").write_text(pubspec)
        (app / "lib/main.dart").write_text("void main() {}")
        (app / "android/build.gradle.kts").touch()
        (app / "android/app/build.gradle").touch()
        (app / "linux/CMakeLists.txt").touch()
        (app / "linux/runner/CMakeLists.txt").touch()
        (package / "pubspec.yaml").write_text(pubspec)
        (dart / "pubspec.yaml").write_text("name: indexer\nenvironment:\n  sdk: ^3.0.0")
        result = json.loads(self.invoke("init", "--scan-only", str(suite)).stdout)
        projects = {p["path"]: p for p in result["projects"]}
        self.assertEqual(set(projects), {"client", "client/packages/tokens", "indexer"})
        self.assertEqual(projects["client"]["technologies"], ["Flutter", "Dart"])
        self.assertIn("app", projects["client"]["roles"])
        self.assertIn("client/lib/main.dart", projects["client"]["evidence"])
        self.assertNotIn("app", projects["client/packages/tokens"]["roles"])
        self.assertEqual(projects["indexer"]["technologies"], ["Dart"])

    def test_arbitrary_projects_and_roles_survive_rescan(self):
        suite = self.root.parent / "unknown suite"
        self.subdir = suite
        project = suite / "devices" / "backend"
        sibling = suite / "devices" / "second"
        for folder in (project, sibling, suite / "site"):
            folder.mkdir(parents=True)
        (suite / "site/package.json").write_text("{}")
        binary = project / "circuit.xyz123"
        binary.write_bytes(bytes(range(256)))
        (sibling / "MakeDevice").touch()
        result = json.loads(self.invoke("init", "--scan-only").stdout)
        review = {item["path"]: item["sample_files"] for item in result["candidate_directories"]}
        self.assertEqual(review, {"devices/backend": ["circuit.xyz123"], "devices/second": ["MakeDevice"]})
        override = {"projects": {"devices/backend": {"roles": ["장치 보정"], "technologies": ["사내 설계 도구"],
                               "evidence": ["devices/backend/circuit.xyz123"]}}}
        (suite / ".blue-harness/ownership.json").write_text(json.dumps(override))
        for _ in range(2):
            result = json.loads(self.invoke("init", "--scan-only").stdout)
            project = next(p for p in result["projects"] if p["path"] == "devices/backend")
            for field, expected in override["projects"]["devices/backend"].items():
                self.assertEqual(project[field], expected)
            self.assertEqual([x["path"] for x in result["candidate_directories"]], ["devices/second"])

    def test_full_init_calls_chosen_runtime(self):
        self.configure("codex")
        result = self.invoke("init", str(self.root), check=False)
        cmd, flags, prompt, cwd = json.loads(result.stdout)
        self.assertEqual((cwd, cmd), (str(self.root), "codex"))
        self.assertIn("workspace-write", flags)
        self.assertIn("--scan-only", prompt)
        self.assertIn("ownership.json", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.env["TEST_EXIT"] = "9"
        result = self.invoke("init", str(self.root), "--runtime", "claude", check=False)
        self.assertEqual(json.loads(result.stdout)[0], "claude")
        self.assertEqual(result.returncode, 9)

    def test_workspace_refresh_and_isolation(self):
        # An ordinary Git monorepo can contain packages and a standalone docs directory.
        for name in ("one", "two"):
            folder = self.root / "modules" / name
            folder.mkdir(parents=True)
            (folder / "package.json").write_text("{}")
        docs = self.root / "handbook"
        docs.mkdir()
        (docs / "terms.md").write_text("# 결제 정책")
        self.invoke("init", "--scan-only", str(self.root))
        index = self.root / ".blue-harness" / "workspace.json"
        self.assertEqual({x["path"] for x in json.loads(index.read_text())["projects"]},
                         {".", "modules/one", "modules/two", "handbook"})
        before = index.read_bytes()
        self.invoke("init", "--scan-only", str(self.subdir))
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(json.loads(self.invoke("init", "--scan-only").stdout)["projects"][0]["path"], ".")
        (self.root / "modules/one").rename(self.root / "modules/renamed")
        updated = json.loads(self.invoke("init", "--scan-only", str(self.root)).stdout)
        self.assertIn("modules/renamed", [item["path"] for item in updated["projects"]])
        self.assertNotIn("modules/one", [item["path"] for item in updated["projects"]])

    def test_start_hook(self):
        hook = json.loads((PLUGIN / "hooks/hooks.json").read_text())["hooks"]["SessionStart"][0]["hooks"][0]
        result = subprocess.run(["sh", "-c", hook["command"]], cwd=self.subdir, check=True,
                                env={**self.env, "CLAUDE_PLUGIN_ROOT": str(PLUGIN)},
                                text=True, capture_output=True)
        self.assertEqual(result.stdout, (PLUGIN / "AGENTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
