import os
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))

import profiles
import workspace
import workflow


def repo(path):
    path.mkdir()
    for args in (("init", "-b", "main"), ("config", "user.name", "Example"),
                 ("config", "user.email", "example@example.invalid")):
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)
    (path / "feature.py").write_text("def checkout():\n    return True\n")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "example"], check=True, capture_output=True)
    return path


class ProfileFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        env = patch.dict(os.environ, {"BLUE_HARNESS_HOME": str(self.root / "home")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(profiles.SCOPE_ENV, None)

    def register(self, profile, paths):
        profiles.initialize(profile)
        spec = self.root / (profile + ".md")
        spec.write_text("# Checkout\n")
        return profiles.register(profile, "shop",
                                 profiles.source_entries([f"r{i}={p}" for i, p in enumerate(paths)], True),
                                 profiles.source_entries([f"spec={spec}"]), "refs/heads/main")

class ProfilesTest(ProfileFixture):
    def test_spec_registration_rejects_overlapping_sources_in_both_orders(self):
        import graph_knowledge as graph
        a, b = repo(self.root / "a"), repo(self.root / "b")
        docs = self.root / "docs"
        docs.mkdir()
        foreign = docs / "private.md"
        foreign.write_text("# Private company policy")
        profiles.initialize("alpha")
        profiles.initialize("beta")

        def register(profile, code, spec):
            return profiles.register(profile, "shop", profiles.source_entries([f"main={code}"], True),
                                     profiles.source_entries([f"spec={spec}"]), "refs/heads/main")

        alpha = register("alpha", a, docs)
        for spec in (foreign, docs, a / "feature.py", a / ".git/config", profiles.home() / "README.md"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                register("beta", b, spec)
        nested_repo = repo(docs / "nested-repo")
        separate = self.root / "separate.md"
        separate.write_text("# Separate")
        with self.assertRaises(ValueError):
            register("beta", nested_repo, separate)

        # Simulate a pre-fix registry containing overlapping Spec roots.
        beta = dict(alpha, profile_id="beta", repositories=profiles.source_entries([f"main={b}"], True),
                    specs=profiles.source_entries([f"spec={foreign}"]))
        path = profiles.project_path("beta", "shop") / "project.json"
        path.parent.mkdir(parents=True)
        profiles.write(path, beta)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            list(graph.spec_paths(alpha))
        with self.assertRaisesRegex(ValueError, "overlaps"):
            list(graph.spec_paths(beta))
        with self.assertRaises(ValueError):
            graph.evidence_bytes(alpha, {"source_id": "spec", "path": str(foreign)}, None)
        profiles.pin(alpha, a)
        unavailable = graph.context("private policy", "overlap")
        self.assertEqual(unavailable["status"], "unavailable")
        self.assertIn("overlaps", unavailable["discovery_error"])
        self.assertIn("result_id", unavailable)
        self.assertNotIn("# Private company policy", json.dumps(unavailable))
        profiles.pin(None)

        # The inverse registration order must also reject a containing root.
        c, d = repo(self.root / "c"), repo(self.root / "d")
        other_docs = self.root / "other-docs"
        other_docs.mkdir()
        other_file = other_docs / "private.md"
        other_file.write_text("# Private")
        profiles.initialize("gamma")
        profiles.initialize("delta")
        register("gamma", c, other_file)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            register("delta", d, other_docs)
        linked = self.root / "linked"
        subprocess.run(["git", "-C", str(c), "worktree", "add", "--detach", str(linked)],
                       check=True, capture_output=True)
        (linked / "spec.md").write_text("# Linked private policy")
        with self.assertRaisesRegex(ValueError, "different registered repository"):
            register("delta", d, linked / "spec.md")

    def test_registered_style_guide_init_and_ui_brief(self):
        code = repo(self.root / "web")
        record = self.register("alpha", [code])
        (code / "package.json").write_text('{"dependencies":{"react":"*"}}')
        (code / "theme.css").write_text(".button { color: navy; }")
        foreign = repo(code / "other")
        self.register("beta", [foreign])
        (foreign / "theme.css").write_text(".button { color: magenta; }")
        profiles.pin(record, code)
        def cli(*args):
            return json.loads(subprocess.check_output([sys.executable, str(SCRIPTS / "blue.py"), *args],
                                                      cwd=code, text=True))
        index = cli("init", "--scan-only")
        guide = Path(next(item["style_guide"] for item in index["projects"] if item["path"] == "."))
        self.assertIn(profiles.runtime_path(record), guide.parents)
        self.assertIn("navy", guide.with_name("reference.md").read_text())
        self.assertNotIn("magenta", guide.with_name("reference.md").read_text())
        self.assertTrue(all("style_guide" not in item for item in index["projects"] if item["path"] == "other"))
        guide.write_text("ALPHA_CUSTOM")
        guide.with_name("project.md").write_text("ALPHA_PROJECT")
        brief = cli("workflow", "brief", "ui-review", "--step", "ui-design-review")["style_guide"]
        self.assertEqual(brief["path"], str(guide))
        self.assertEqual(brief["guide.md"], "ALPHA_CUSTOM")
        self.assertEqual(brief["project.md"], "ALPHA_PROJECT")
        cli("init", "--scan-only")
        self.assertEqual(guide.read_text(), "ALPHA_CUSTOM")

    def test_health_and_dashboard_only_include_selected_company(self):
        import dashboard
        import health
        import style_guide
        suite = self.root / "suite"
        suite.mkdir()
        a, b, external = (repo(path) for path in (suite / "a", suite / "b", self.root / "external"))
        record = self.register("alpha", [a, external])
        other = self.register("beta", [b])
        for folder in (a, b, external):
            (folder / "AGENTS.md").write_text("모든 소스코드 파일을 분석한다.\n")
        workspace.initialize(suite)
        profiles.pin(record, a)
        paths = health.sources(suite, {}, a, True)
        self.assertIn(a / "AGENTS.md", paths)
        self.assertIn(external / "AGENTS.md", paths)
        self.assertNotIn(b / "AGENTS.md", paths)
        self.assertTrue(all(not str(row["path"]).startswith("b/") and row["path"] != "b" for row in dashboard.profile_rows(suite)))
        self.assertEqual(dashboard.display_path(suite, external), external)
        guide = style_guide.directory(suite, "a")
        guide.mkdir(parents=True)
        (guide / "guide.md").write_text("ALPHA_GUIDE")
        self.assertIn("ALPHA_GUIDE", dashboard.design_guides(suite))
        self.assertIn(str(guide / "guide.md"), dashboard.design_guides(suite))
        profiles.pin(other, b)
        self.assertTrue(any(row["path"] == "b" for row in dashboard.profile_rows(suite)))
        self.assertFalse(any(row["path"] == "a" for row in dashboard.profile_rows(suite)))
        self.assertNotIn("ALPHA_GUIDE", dashboard.design_guides(suite))

    def test_pr_rejects_foreign_repository_before_api_or_database(self):
        import blue
        import issues
        a, b = repo(self.root / "a"), repo(self.root / "b")
        record = self.register("alpha", [a])
        self.register("beta", [b])
        for folder in (a, b):
            profiles.git(folder, "remote", "add", "origin", f"https://github.com/example/{folder.name}.git")
        profiles.pin(record, a)
        previous = Path.cwd()
        os.chdir(a)
        self.addCleanup(os.chdir, previous)
        url = "https://github.com/example/b/pull/7"
        with patch.dict(os.environ), patch.object(issues, "api") as api, patch.object(workflow, "database") as db:
            os.environ.pop("BLUE_HARNESS_CHILD", None)
            os.environ.pop("BLUE_HARNESS_OBSERVER", None)
            for args in (("context", url), ("summarize", url), ("review", url), ("review", url, "--preview")):
                with self.subTest(args=args), patch.object(sys, "argv", ["blue.py", "pr", *args]):
                    with self.assertRaisesRegex(ValueError, "profile"):
                        blue.main()
            api.assert_not_called()
            db.assert_not_called()

    def test_registry_and_runtime_isolation(self):
        a, b, c = (repo(self.root / name) for name in ("a", "b", "c"))
        first = self.register("alpha", [a, b])
        personal = profiles.home() / "personal/settings/example.json"
        personal.write_text("{}")
        second = self.register("beta", [c])
        self.assertEqual(profiles.detect(b), first)
        self.assertEqual(profiles.detect(c), second)
        worktree = self.root / "linked"
        subprocess.run(["git", "-C", str(a), "worktree", "add", "--detach", str(worktree)],
                       capture_output=True, check=True)
        self.assertEqual(profiles.detect(worktree), first)
        self.assertEqual(self.register("alpha", [a, b]), first)
        self.assertEqual(personal.read_text(), "{}")
        with self.assertRaises(ValueError):
            self.register("beta", [a])
        with self.assertRaises(ValueError):
            profiles.select(a, "beta", "shop")
        profiles.pin(first)
        with workflow.database(a) as db:
            db.execute("INSERT INTO runs VALUES (?,?)", ("same", "{}"))
        first_runtime = workspace.runtime_dir(a)
        profiles.pin(second)
        with workflow.database(c) as db:
            self.assertIsNone(db.execute("SELECT data FROM runs WHERE id='same'").fetchone())
        self.assertNotEqual(workspace.runtime_dir(c), first_runtime)
        profiles.pin(None)
        self.assertEqual(workspace.runtime_dir(a), a / ".blue-harness/runtime")
        self.assertFalse(workspace.runtime_dir(a).exists())
        self.assertTrue(all((path / "README.md").is_file() for path in profiles.home().rglob("*") if path.is_dir()))

    def test_nested_company_history_isolation(self):
        import dashboard
        from harness_history import History
        outer = repo(self.root / "outer")
        inner = repo(outer / "nested")
        external = repo(self.root / "external")
        first = self.register("alpha", [outer, external])
        second = self.register("beta", [inner])
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE projects(id INTEGER, path TEXT);
            CREATE TABLE tasks(id TEXT, project INTEGER, title TEXT, engine TEXT, stage TEXT, status TEXT, updated INTEGER);
            CREATE TABLE agent_runs(id TEXT, task TEXT, role TEXT, engine TEXT, state TEXT, started INTEGER, ended INTEGER, objective TEXT);
            CREATE TABLE mcp_clients(project INTEGER, client TEXT, seen INTEGER, last_call INTEGER, ended INTEGER);
            CREATE TABLE agent_mcp(task TEXT, server TEXT, engine TEXT, status TEXT, tool TEXT, observed INTEGER);
            CREATE TABLE events(id INTEGER, task TEXT, at INTEGER, kind TEXT, detail TEXT);
        """)
        db.executemany("INSERT INTO projects VALUES (?,?)", [(1, str(outer)), (2, str(inner)),
                                                              (3, str(inner / "deleted")), (4, str(external))])
        for key in (1, 2, 3, 4):
            db.execute("INSERT INTO tasks VALUES (?,?,'task','engine','stage','done',1)", (str(key), key))
            db.execute("INSERT INTO agent_runs VALUES (?,?, 'role','engine','done',1,2,'objective')", (str(key), str(key)))
            db.execute("INSERT INTO mcp_clients VALUES (?,'client',1,1,NULL)", (key,))
            db.execute("INSERT INTO agent_mcp VALUES (?,'server','engine','done','tool',1)", (str(key),))
            db.execute("INSERT INTO events VALUES (?,?,1,'event','detail')", (key, str(key)))
        for record, root, expected in ((first, outer, {"1", "4"}), (second, inner, {"2", "3"})):
            profiles.pin(record, root)
            history = History(db, root)
            self.assertEqual({row[0] for row in history.tasks()}, expected)
            self.assertEqual({row[0] for row in history.agents("", 0, 10)}, expected)
            self.assertEqual(len(history.clients()), len(expected))
            self.assertEqual({row[5] for row in history.servers(0, 10)}, expected)
            self.assertEqual({key for key in ("1", "2", "3", "4") if history.events(key, 0, 10)}, expected)
            rows = dashboard.workspace_rows(root, None, workspace.runtime_dir(root), history)
            self.assertEqual({row["id"] for row in rows}, expected)
            mcp = dashboard.mcp_view(root, None, history, {}, 1)
            if record == first:
                self.assertIn(str(external), mcp)
                self.assertIn(str(external), dashboard.harness_task(root, history, "4", 1))
            else:
                self.assertNotIn(str(external), mcp)
                with self.assertRaises(KeyError):
                    dashboard.harness_task(root, history, "4", 1)

    def test_personal_rules_per_repository_and_action_brief(self):
        import rules
        a, b = repo(self.root / "a"), repo(self.root / "b")
        profiles.initialize("alpha")
        spec = self.root / "spec.md"
        spec.write_text("# Example")
        record = profiles.register("alpha", "shop", profiles.source_entries([f"a={a}", f"b={b}"], True),
                                   profiles.source_entries([f"spec={spec}"]), "refs/heads/main", self.root)
        profiles.pin(record, a)
        for project, name in ((a, "alpha.md"), (b, "beta.md")):
            (project / name).write_text(name)
            rules.update(project, "common", None, {"instruction_files": [name]}, workflow.NAMES,
                         workflow.steps, personal=True)
        self.assertNotEqual(rules.rule_path(a, True), rules.rule_path(b, True))
        self.assertEqual(rules.resolve(a, "backend")["references"], {"alpha.md": "alpha.md"})
        self.assertEqual(rules.resolve(b, "backend")["references"], {"beta.md": "beta.md"})
        cmd = [sys.executable, str(SCRIPTS / "blue.py")]
        env = dict(os.environ)
        env.pop(profiles.SCOPE_ENV)
        for prefix in ([], ["--profile", "legacy"]):
            response = subprocess.run([*cmd, *prefix, "workflow", "brief", "issue-create", "--step", "issue-publish"],
                                      cwd=a, env=env, capture_output=True, text=True)
            self.assertEqual(response.returncode, 0, response.stderr)
            self.assertEqual(json.loads(response.stdout)["action"], "github-create")

    def test_invalid_paths(self):
        profiles.initialize()
        with self.assertRaises(ValueError):
            profiles.initialize("../escape")
        (profiles.home() / "profiles/linked").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            profiles.initialize("linked")

    def test_orca_rejects_cross_profile_targets_before_handoff(self):
        suite = self.root / "suite"
        suite.mkdir()
        a, b = repo(suite / "a"), repo(suite / "b")
        record = self.register("alpha", [a])
        self.register("beta", [b])
        for folder in (a, b):
            profiles.git(folder, "remote", "add", "origin", f"https://github.com/example/{folder.name}.git")
        (a / "policy.md").write_text("# Policy")
        (b / "policy.md").write_text("# Policy")
        workspace.initialize(suite)
        (suite / ".blue-harness/ownership.json").write_text(json.dumps({"policies": {
            "other": {"project": "b", "source": "b/policy.md"},
            "related": {"project": "a", "source": "a/policy.md", "related": {"docs": ["b/policy.md"]}}}}))
        profiles.pin(record, a)
        cli = [sys.executable, str(SCRIPTS / "blue.py"), "workflow", "--workspace", str(suite)]
        brief = ["brief", "implementation", "--step", "preflight", "--run-id", "forbidden"]
        announce = ["announce", "implementation", "--step", "preflight", "--run-id", "forbidden",
                    "--dispatch", "d1", "--runtime", "codex", "--event", "started"]
        for args in ([*brief, "--project", "b"], [*brief, "--topic", "other"],
                     [*brief, "--topic", "related"],
                     ["brief", "issue-create", "--step", "issue-draft", "--issue-project", "b"],
                     [*brief, "--issue-url", "https://github.com/example/b/issues/1"],
                     [*announce, "--project", "b"], [*announce, "--worker-directory", str(b)],
                     [*announce, "--issue-url", "https://github.com/example/b/issues/1"],
                     ["orca-run", "forbidden", "--event", "started", "--task", "Example",
                      "--issue-url", "https://github.com/example/b/issues/1"]):
            with self.subTest(args=args):
                response = subprocess.run([*cli, *args], cwd=a, capture_output=True, text=True)
                self.assertNotEqual(response.returncode, 0)
                self.assertIn("profile", response.stderr)
                self.assertEqual(response.stdout, "")
        with workflow.database(suite) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM events WHERE run='orca:forbidden'").fetchone())
        self.assertFalse((profiles.project_path("alpha", "shop") / "graphs/index.sqlite3").exists())
        response = subprocess.run([*cli, "brief", "implementation", "--step", "preflight", "--project", "a"],
                                  cwd=a, capture_output=True, text=True)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(json.loads(response.stdout)["profile_scope"]["profile_id"], "alpha")

    def test_local_roles_and_issue_commands_reject_cross_profile_targets(self):
        import blue
        import issues
        suite = self.root / "suite"
        suite.mkdir()
        a, b = repo(suite / "a"), repo(suite / "b")
        record = self.register("alpha", [a])
        self.register("beta", [b])
        for folder in (a, b):
            profiles.git(folder, "remote", "add", "origin", f"https://github.com/example/{folder.name}.git")
            (folder / "policy.md").write_text("# Policy")
        workspace.initialize(suite)
        (suite / ".blue-harness/ownership.json").write_text(json.dumps({"policies": {
            "ours": {"project": "a", "source": "a/policy.md"},
            "other": {"project": "b", "source": "b/policy.md"},
            "related": {"project": "a", "source": "a/policy.md", "related": {"docs": ["b/policy.md"]}}}}))
        profiles.pin(record, a)
        fields = self.root / "fields.json"
        fields.write_text(json.dumps({"title": "Example", "body": "Example"}))
        other_issue = "https://github.com/example/b/issues/1"
        own_issue = "https://github.com/example/a/issues/1"
        previous = Path.cwd()
        os.chdir(a)
        self.addCleanup(os.chdir, previous)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("BLUE_HARNESS_CHILD", None)
        os.environ.pop("BLUE_HARNESS_OBSERVER", None)
        local = ["workflow", "--workspace", str(suite)]
        start = [*local, "start", "implementation", "--task", "Example"]
        for args in (["policy-target", "--topic", "other"], ["policy-target", "--topic", "related"],
                     ["run", "policy", "--topic", "other", "--task", "Example"],
                     ["run", "policy", "--topic", "related", "--task", "Example"],
                     [*start, "--project", "b"], [*start, "--topic", "other"],
                     [*start, "--topic", "related"], [*start, "--issue-project", "b"],
                     [*start, "--issue-url", other_issue],
                     [*local, "resume", "missing", "--answer", "Example", "--issue-url", other_issue],
                     [*local, "resume", "missing", "--answer", "Example", "--topic", "related"],
                     [*local, "continue-issue", other_issue], [*local, "issue-context", other_issue],
                     [*local, "issue-link", own_issue, "related", other_issue],
                     [*local, "issue-event", "missing", "--issue-url", other_issue, "--comment-id", "1"],
                     [*local, "publish-issue", "--project", "b", "--request-id", "forbidden",
                      "--fields-file", str(fields)]):
            with self.subTest(args=args), patch.object(sys, "argv", ["blue.py", *args]), \
                    patch.object(blue, "run_role") as role, patch.object(workflow, "drive") as drive, \
                    patch.object(issues, "publish") as publish, patch.object(issues, "api") as api:
                with self.assertRaisesRegex(ValueError, "profile"):
                    blue.main()
                for external in (role, drive, publish, api):
                    external.assert_not_called()
        with workflow.database(suite) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM issue_links").fetchone()[0], 0)
            # Runs created before the boundary fix must also be checked on resume.
            prior = dict(id="prior", project="a", workflow="implementation", topic=None,
                         state="waiting", work_issue=other_issue, history=[])
            with db:
                db.execute("INSERT INTO runs VALUES (?,?)", (prior["id"], json.dumps(prior)))
        with patch.object(sys, "argv", ["blue.py", *local, "resume", "prior", "--answer", "Example"]), \
                patch.object(workflow, "drive") as drive:
            with self.assertRaisesRegex(ValueError, "profile"):
                blue.main()
            drive.assert_not_called()
        with workflow.database(suite) as db:
            self.assertEqual(workflow.load(db, "prior"), prior)
            stale = dict(prior, work_issue=own_issue, issue_project="b", cursor=0,
                         steps=[{"id": "issue-publish", "action": "github-create"}])
            with patch.object(workflow, "record"), patch.object(issues, "publish") as publish:
                workflow.drive(db, suite, stale, None, None)
                self.assertEqual(stale["state"], "failed")
                self.assertIn("profile", stale["reason"])
                publish.assert_not_called()
        self.assertEqual(workspace.target(suite, "ours")["project"], str(a))
        issues.check_issue_target(own_issue)

        # A local issue format may redirect a valid checkout to a foreign origin.
        (a / ".blue-harness").mkdir(exist_ok=True)
        (a / ".blue-harness/issues.json").write_text(json.dumps({"repository": "example/b"}))
        with workflow.database(suite) as db, patch.object(issues, "api") as api:
            with self.assertRaisesRegex(ValueError, "profile"):
                issues.publish(db, a, "redirected", {"title": "Example", "body": "Example"})
            api.assert_not_called()

    def test_concurrent_registration(self):
        a = repo(self.root / "a")
        profiles.initialize("alpha")
        spec = self.root / "spec.md"
        spec.write_text("# Example")
        def register():
            return profiles.register("alpha", "shop", profiles.source_entries([f"main={a}"], True),
                                     profiles.source_entries([f"spec={spec}"]), "refs/heads/main")
        with ThreadPoolExecutor(max_workers=4) as executor:
            records = list(executor.map(lambda _: register(), range(8)))
        self.assertTrue(all(record == records[0] for record in records))

    def test_discovery_inventory_without_optional_engine(self):
        import graph_knowledge as graph
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        profiles.pin(record, code)
        with patch.object(graph, "engine", side_effect=ValueError("Optional RDF engine unavailable")):
            result = graph.context("Checkout", "first")
        self.assertEqual(result["status"], "unavailable")
        self.assertIn(record["specs"]["spec"]["path"], result["discovery"]["spec_files"])
        self.assertIn("feature.py", result["discovery"]["repositories"]["r0"]["paths"])
        self.assertIn("Optional RDF engine unavailable", result["discovery"]["candidate_error"])
        self.assertEqual(graph.load_result(record, result["result_id"])["status"], "unavailable")

    def test_cli_outside_git(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "blue.py"), "profile", "init"],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((profiles.home() / "profiles/personal/profile.json").is_file())


if __name__ == "__main__":
    unittest.main()
