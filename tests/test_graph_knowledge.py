import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import subprocess
import unittest
from unittest.mock import patch

from test_profiles import ProfileFixture, repo, SCRIPTS

import graph_knowledge as graph
import profiles


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("rdflib", "owlrl", "pyshacl")),
                     "Optional RDF engine not installed")
class GraphTest(ProfileFixture):
    def test_replaced_repository_is_rejected_before_extraction_or_fetch(self):
        a, b = repo(self.root / "a"), repo(self.root / "b")
        alpha = self.register("alpha", [a])
        self.register("beta", [b])
        original = profiles.git(a, "rev-parse", "HEAD")
        observed = graph.observe(alpha, "r0", original)
        (b / "private.py").write_text("def private_policy():\n    return True\n")
        profiles.git(b, "add", ".")
        profiles.git(b, "commit", "-m", "private")
        foreign = profiles.git(b, "rev-parse", "HEAD")
        a.rename(self.root / "original")
        a.symlink_to(b, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            graph.observe(alpha, "r0", foreign)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            graph.code_extraction(alpha, "r0", alpha["repositories"]["r0"], original)
        alpha["repositories"]["r0"]["integration_ref"] = "refs/remotes/origin/main"
        with patch.object(graph.subprocess, "run", wraps=subprocess.run) as git:
            outcome = graph.sync(alpha, validate=False)
        commands = [call.args[0][3] for call in git.call_args_list if len(call.args[0]) > 3]
        self.assertNotIn("fetch", commands)
        self.assertNotIn("ls-tree", commands)
        self.assertNotIn("cat-file", commands)
        self.assertIn("identity changed", outcome["issues"][0])
        self.assertEqual(outcome["observed"], {})
        self.assertEqual(outcome["review_ranges"], [])
        with graph.database(alpha) as db:
            self.assertEqual(dict(db.execute("SELECT slot,id FROM heads"))["observed:r0"], observed)
            self.assertFalse(db.execute("SELECT * FROM integration_pending").fetchall())

    def test_observe_and_sync_preserve_pending_range_atomically(self):
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        base = profiles.git(code, "rev-parse", "HEAD")
        graph.observe(record, "r0", base)

        def commit(value):
            (code / "feature.py").write_text(f"def checkout():\n    return {value}\n")
            profiles.git(code, "add", ".")
            profiles.git(code, "commit", "-m", str(value))
            return profiles.git(code, "rev-parse", "HEAD")

        second = commit(2)
        observed = graph.observe(record, "r0", second)
        pending = graph.sync(record, validate=False)["review_ranges"]
        self.assertEqual([(r["base"], r["head"]) for r in pending], [(base, second)])
        third = commit(3)
        with graph.database(record) as db:
            db.execute("CREATE TRIGGER fail_observed BEFORE INSERT ON heads WHEN NEW.slot='observed:r0' "
                       "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            graph.observe(record, "r0", third)
        with graph.database(record) as db:
            self.assertEqual(dict(db.execute("SELECT slot,id FROM heads"))["observed:r0"], observed)
            self.assertEqual(db.execute("SELECT base,head FROM integration_pending").fetchall(), [(base, second)])
            db.execute("DROP TRIGGER fail_observed")
        updated = graph.sync(record, validate=False)
        self.assertTrue(updated["observed"]["r0"]["updated"])
        self.assertEqual([(r["base"], r["head"]) for r in updated["review_ranges"]], [(base, third)])
        graph.observe(record, "r0", third)
        self.assertEqual(graph.sync(record, validate=False)["review_ranges"], updated["review_ranges"])
        ref = record["repositories"]["r0"]["integration_ref"]
        for older, newer in ((base, second), (second, third)):
            graph.integration_receipt(record, "r0", ref, older, newer, "test-result", {"status": "ok"})
            self.assertEqual(graph.sync(record, validate=False)["review_ranges"], updated["review_ranges"])
            self.assertIsNone(graph.last_verified_commit(record, "r0", ref))
            self.assertEqual(graph.branch_review_base(record, "r0", ref), base)
        graph.integration_receipt(record, "r0", ref, base, third, "test-result", {"status": "ok"})
        self.assertEqual(graph.sync(record, validate=False)["review_ranges"], [])
        self.assertEqual(graph.last_verified_commit(record, "r0", ref), third)
        self.assertEqual(graph.branch_review_base(record, "r0", ref), third)
        graph.integration_receipt(record, "r0", ref, base, second, "late-result", {"status": "ok"})
        self.assertEqual(graph.last_verified_commit(record, "r0", ref), third)

    def test_candidate_sources_respect_layer_and_approval_scope(self):
        a, b, c = (repo(self.root / name) for name in ("a", "b", "c"))
        alpha = self.register("alpha", [a])
        beta = self.register("beta", [b])
        spec = self.root / "more.md"
        spec.write_text("# More\n")
        profiles.register("alpha", "other", profiles.source_entries([f"r0={c}"], True),
                          profiles.source_entries([f"spec={spec}"]), "refs/heads/main")
        turtle = "@prefix bh: <urn:blue-harness:> . bh:feature a bh:Feature ."
        for folder in (a, b, c, profiles.profile_path("beta") / "knowledge",
                       profiles.runtime_path(beta, "cache"), self.root):
            (folder / "candidate.ttl").write_text(turtle)
        for source in (b / "candidate.ttl", b / ".git/config", profiles.profile_path("beta") / "knowledge/candidate.ttl",
                       profiles.runtime_path(beta, "cache") / "candidate.ttl", Path(beta["specs"]["spec"]["path"])):
            for target, layer in (("expected", "project"), ("knowledge", "project"),
                                  ("ontology", "profile"), ("knowledge", "personal")):
                with self.subTest(source=source, target=target, layer=layer), self.assertRaises(ValueError):
                    graph.propose(alpha, source, target, layer)
        with self.assertRaises(ValueError):
            graph.propose(alpha, c / "candidate.ttl", "knowledge", "project")
        with self.assertRaises(ValueError):
            graph.propose(alpha, a / "candidate.ttl", "knowledge", "personal")
        graph.propose(alpha, c / "candidate.ttl", "knowledge", "profile")
        graph.propose(alpha, a / "candidate.ttl", "knowledge", "project")
        graph.propose(alpha, self.root / "candidate.ttl", "knowledge", "personal")
        embedded = self.root / "embedded.ttl"
        embedded.write_text(turtle + '\nbh:feature bh:hasEvidence bh:proof . bh:proof bh:path ' + json.dumps(str(b / "feature.py")) + ' .')
        with self.assertRaisesRegex(ValueError, "different profile"):
            graph.propose(alpha, embedded, "knowledge", "project")
        # A permitted proof path cannot mask a second forbidden path.
        mixed = embedded.read_text() + '\nbh:proof bh:path ' + json.dumps(str(a / "feature.py")) + ' .'
        embedded.write_text(mixed)
        with self.assertRaises(ValueError):
            graph.propose(alpha, embedded, "knowledge", "project")
        old_mixed = graph.store(alpha, "candidate", mixed, [], dict(target="knowledge", layer="project",
                                source=str(embedded), sha256=graph.digest(mixed.encode())))
        with self.assertRaises(ValueError):
            graph.approve(alpha, old_mixed)
        with graph.database(alpha) as db:
            self.assertIsNone(db.execute("SELECT id FROM approvals WHERE id=?", (old_mixed,)).fetchone())
        ns = '@prefix bh: <urn:blue-harness:> . bh:feature bh:hasEvidence bh:proof . '
        for prop in ("source_id", "path", "locator", "sha256", "revision", "method", "label"):
            with self.subTest(prop=prop), self.assertRaisesRegex(ValueError, "at most one"):
                graph.embedded_evidence(graph.parse(ns + f'bh:proof bh:{prop} "first", "second" .'))
        link = self.root / "linked.ttl"
        link.symlink_to(b / "candidate.ttl")
        with self.assertRaises(ValueError):
            graph.propose(alpha, link, "knowledge", "project")
        # Candidates created before the ownership check still require validation at approval.
        old = graph.store(alpha, "candidate", turtle, [], dict(target="knowledge", layer="project",
                          source=str(b / "candidate.ttl"), sha256=graph.digest(turtle.encode())))
        with self.assertRaises(ValueError):
            graph.approve(alpha, old)
        with graph.database(alpha) as db:
            self.assertIsNone(db.execute("SELECT id FROM approvals WHERE id=?", (old,)).fetchone())

    def test_graph_lifecycle(self):
        code = repo(self.root / "repo")
        registered = self.register("alpha", [code])
        candidate = graph.scan(registered)
        self.assertEqual(graph.evaluate(registered, "search", "Checkout")["matches"], [])
        pending = graph.evaluate(registered, "search", "Checkout", candidate)
        self.assertTrue(pending["matches"])
        graph.approve(registered, candidate)
        with graph.database(registered) as db:
            self.assertTrue(all(graph.verify_evidence(registered, item)["verification"] == "verified"
                                for item in graph.revision(db, candidate)["evidence"]))
        sha = profiles.git(code, "rev-parse", "HEAD")
        observed = graph.observe(registered, "r0", sha)
        with graph.database(registered) as db:
            proof = graph.revision(db, observed)["evidence"][0]["node"] + ":evidence"
        result = graph.evaluate(registered, "search", "checkout")
        self.assertEqual(result["status"], "ok")
        self.assertTrue(any(item["revision"] == sha for item in result["evidence"]))
        self.assertEqual(profiles.read(profiles.runtime_path(registered, "cache") /
                                       (result["result_id"] + ".json")), result)
        ttl = self.root / "feature.ttl"
        ttl.write_text("""
@prefix bh: <urn:blue-harness:> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
bh:checkout a bh:Feature ; rdfs:label "Checkout" .
bh:code a bh:Implementation ; bh:implements bh:checkout ; bh:hasEvidence <PROOF> .
""".replace("PROOF", proof))
        key = graph.propose(registered, ttl, "knowledge", "project")
        graph.approve(registered, key)
        query = "PREFIX bh: <urn:blue-harness:> ASK { bh:checkout bh:implementedBy bh:code }"
        self.assertTrue(graph.evaluate(registered, "query", query)["answer"]["boolean"])
        self.assertFalse(graph.evaluate(registered, "validate")["conforms"])
        revised = self.root / "replacement.ttl"
        revised.write_text("@prefix bh: <urn:blue-harness:> . bh:checkout a bh:Feature .")
        replacement = graph.propose(registered, revised, "knowledge", "project", replace=key)
        graph.approve(registered, replacement)
        self.assertFalse(graph.evaluate(registered, "query", query)["answer"]["boolean"])
        graph.approve(registered, key)
        self.assertFalse(graph.evaluate(registered, "query", query)["answer"]["boolean"])
        for query in ("SELECT * WHERE { SERVICE <https://example.invalid> {?s ?p ?o} }",
                      "SELECT * FROM <https://example.invalid> WHERE {?s ?p ?o}",
                      "INSERT DATA {<urn:a> <urn:b> <urn:c>}"):
            with self.assertRaises(ValueError):
                graph.evaluate(registered, "query", query)
        for query in ("SELECT ?s WHERE {?s a <urn:blue-harness:Feature>}",
                      "CONSTRUCT {?s ?p ?o} WHERE {?s ?p ?o} LIMIT 1",
                      "DESCRIBE <urn:blue-harness:checkout>"):
            self.assertTrue(graph.evaluate(registered, "query", query)["answer"])
        profiles.pin(registered)
        first = graph.context("Checkout", "run")
        self.assertEqual(graph.context("Other", "run"), first)
        spec = Path(registered["specs"]["spec"]["path"])
        spec.write_text("# Changed\n")
        with self.assertRaises(ValueError):
            graph.approve(registered, candidate)
        with graph.database(registered) as db:
            self.assertTrue(all(graph.verify_evidence(registered, item)["verification"] == "changed"
                                for item in graph.revision(db, candidate)["evidence"]))
        another = self.register("beta", [repo(self.root / "other")])
        self.assertEqual(graph.evaluate(another, "search", "checkout")["matches"], [])

    def test_directory_discovery_and_relationship_impact(self):
        code = repo(self.root / "repo")
        profiles.initialize("alpha")
        docs = self.root / "docs"
        nested = docs / "policies"
        nested.mkdir(parents=True)
        spec = docs / "membership.md"
        spec.write_text("# 회원탈퇴\n예약과 리뷰 및 포인트 데이터를 처리한다.\n", encoding="utf-8")
        html = nested / "booking.html"
        html.write_text('<h1 id="booking">예약</h1>', encoding="utf-8")
        outside = self.root / "outside.md"
        outside.write_text("# private")
        (docs / "outside.md").symlink_to(outside)
        (docs / "outside-dir").symlink_to(self.root, target_is_directory=True)
        registered = profiles.register("alpha", "shop", profiles.source_entries([f"main={code}"], True),
                                       profiles.source_entries([f"spec={docs}"]), "refs/heads/main")
        self.assertEqual(profiles.detect(nested), registered)
        profiles.pin(registered, code)
        first = graph.context("회원탈퇴", "first")
        self.assertEqual(first["status"], "incomplete")
        found = first["discovery"]
        self.assertEqual(set(found["spec_files"]), {str(spec), str(html)})
        self.assertIn("main", found["code_candidates"])
        candidate = found["spec_candidate"]
        graph.approve(registered, candidate)
        graph.observe(registered, "main", profiles.git(code, "rev-parse", "HEAD"))
        payload = {"turtle": """
@prefix bh: <urn:blue-harness:> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
bh:withdrawal a bh:Feature ; rdfs:label "회원탈퇴" ; bh:affects bh:booking .
bh:booking a bh:Feature ; rdfs:label "예약" ; bh:requires bh:points .
bh:review a bh:Policy ; rdfs:label "리뷰" ; bh:dependsOn bh:withdrawal .
bh:points a bh:Data ; rdfs:label "포인트" .
""", "evidence": [
            dict(node=graph.NS + node, source_id="spec", path=str(spec), locator="L2",
                 sha256=graph.digest(spec.read_bytes()), revision="working-copy",
                 label="예약과 리뷰 및 포인트 데이터를 처리한다.")
            for node in ("withdrawal", "booking", "review", "points")]}
        analysis = graph.record_analysis({"graph_candidate": payload}, "first", "preflight")
        self.assertEqual(analysis["status"], "candidate")
        key = analysis["revision"]
        self.assertFalse(any(m["label"] == "예약" for m in graph.evaluate(registered, "search", "회원탈퇴")["matches"]))
        graph.approve(registered, key)
        search = graph.evaluate(registered, "search", "회원탈퇴 처리")
        matches = {m["label"]: m for m in search["matches"]}
        self.assertTrue({"회원탈퇴", "예약", "리뷰", "포인트"}.issubset(matches))
        self.assertEqual(matches["리뷰"]["path"][0]["direction"], "reverse")
        self.assertEqual(len(matches["포인트"]["path"]), 2)
        self.assertTrue(matches["예약"]["missing_candidates"])
        self.assertTrue(any(e["method"] == "ai-analysis" and e["verification"] == "verified"
                            for e in search["evidence"]))
        self.assertEqual(graph.context("different", "first"), first)
        new_doc = docs / "new.md"
        new_doc.write_text("# New")
        html.unlink()
        spec.write_text("# 변경")
        changes = graph.evaluate(registered, "search", "회원탈퇴")
        self.assertEqual(changes["spec_changes"], dict(added=[str(new_doc)], deleted=[str(html)], changed=[str(spec)]))
        self.assertEqual(changes["status"], "incomplete")
        self.assertNotEqual(search["result_id"], changes["result_id"])
        self.assertEqual(graph.record_analysis({"graph_candidate": payload}, "second", "architect")["status"], "rejected")
        with self.assertRaises(ValueError):
            graph.approve(registered, candidate)
        with graph.database(registered) as db:
            self.assertEqual(dict(db.execute("SELECT slot,id FROM heads"))["expected"],
                             next(row[0] for row in db.execute("SELECT id FROM revisions")
                                  if graph.revision(db, row[0])["kind"] == "expected"))

    def test_discovery_uses_linked_worktree_head(self):
        code = repo(self.root / "repo")
        profiles.initialize("alpha")
        spec = self.root / "spec.md"
        spec.write_text("# Checkout")
        registered = profiles.register("alpha", "shop", profiles.source_entries([f"r0={code}"], True),
                                       profiles.source_entries([f"spec={spec}"]), "refs/heads/main", self.root)
        linked = self.root / "linked"
        profiles.git(code, "worktree", "add", "-b", "analysis", str(linked))
        (linked / "new.py").write_text("def extra():\n    return True\n")
        profiles.git(linked, "add", ".")
        profiles.git(linked, "commit", "-m", "linked")
        found = json.loads(subprocess.check_output(
            [sys.executable, str(SCRIPTS / "blue.py"), "graph", "--profile", "alpha",
             "--project-id", "shop", "discover"], cwd=linked, text=True))
        repo_info = found["repositories"]["r0"]
        self.assertEqual(repo_info["checkout_path"], str(linked))
        self.assertEqual(repo_info["head"], profiles.git(linked, "rev-parse", "HEAD"))
        self.assertIn("new.py", repo_info["paths"])
        brief = json.loads(subprocess.check_output(
            [sys.executable, str(SCRIPTS / "blue.py"), "workflow", "--workspace", str(self.root),
             "brief", "implementation", "--step", "preflight", "--task", "Checkout"], cwd=linked, text=True))
        self.assertEqual(brief["graph_context"]["discovery"]["repositories"]["r0"]["head"], repo_info["head"])
        with graph.database(registered) as db:
            heads = dict(db.execute("SELECT slot,id FROM heads"))
            self.assertNotIn("expected", heads)
            self.assertEqual(graph.revision(db, heads["observed:r0"])["metadata"]["commit"],
                             profiles.git(code, "rev-parse", "refs/heads/main"))
            item = graph.revision(db, found["code_candidates"]["r0"])
            self.assertTrue(any(e["label"] == "extra" and graph.verify_evidence(registered, e)["verification"] == "verified"
                                for e in item["evidence"]))

    def test_sync_records_integrated_change_and_pending_approval(self):
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        initial = graph.sync(record)
        self.assertTrue(initial["approval_required"])
        self.assertEqual(initial["observed"]["r0"]["commit"], profiles.git(code, "rev-parse", "HEAD"))
        self.assertTrue(graph.pending(record))
        revision = initial["spec_candidate"]
        view = graph.review_candidate(record, revision)
        self.assertTrue(Path(view["report_path"]).is_file())
        graph.approve(record, revision, "Spec verified")
        (code / "feature.py").write_text("def checkout():\n    return False\n")
        profiles.git(code, "add", ".")
        profiles.git(code, "commit", "-m", "integrated update")
        changed = graph.sync(record)
        self.assertFalse(changed["approval_required"])
        self.assertEqual(changed["review_ranges"][0]["head"], profiles.git(code, "rev-parse", "HEAD"))
        self.assertEqual(changed["review_ranges"][0]["base"], initial["observed"]["r0"]["commit"])
        again = graph.sync(record)
        self.assertFalse(again["observed"]["r0"]["updated"])
        self.assertEqual(again["review_ranges"], changed["review_ranges"])
        review = changed["review_ranges"][0]
        graph.integration_receipt(record, "r0", review["ref"], review["base"], review["head"],
                                  changed["validation"]["result_id"], {"status": "rework", "evidence": "regression"})
        self.assertEqual(graph.sync(record)["review_ranges"], changed["review_ranges"])
        self.assertIsNone(graph.last_verified_commit(record, "r0", review["ref"]))
        with graph.database(record) as db:
            self.assertEqual(db.execute("SELECT note FROM approval_details WHERE id=?", (revision,)).fetchone()[0], "Spec verified")
            # Older versions deleted this row even though the failure receipt was retained.
            db.execute("DELETE FROM integration_pending WHERE repository='r0'")
        self.assertEqual(graph.branch_review_base(record, "r0", review["ref"]), review["base"])
        (code / "feature.py").write_text("def checkout():\n    return 1\n")
        profiles.git(code, "commit", "-am", "next integration")
        third = profiles.git(code, "rev-parse", "HEAD")
        updated = graph.sync(record, validate=False)["review_ranges"]
        self.assertEqual([(r["base"], r["head"]) for r in updated], [(review["base"], third)])
        graph.integration_receipt(record, "r0", review["ref"], review["head"], third, "partial", {"status": "ok"})
        self.assertEqual(graph.sync(record, validate=False)["review_ranges"], updated)
        self.assertIsNone(graph.last_verified_commit(record, "r0", review["ref"]))
        graph.integration_receipt(record, "r0", review["ref"], review["base"], third, "complete", {"status": "ok"})
        self.assertEqual(graph.sync(record, validate=False)["review_ranges"], [])
        self.assertEqual(graph.last_verified_commit(record, "r0", review["ref"]), third)

    def test_core_duplicate_and_conflict_are_visible_before_approval(self):
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        candidate_file = self.root / "rule.ttl"
        candidate_file.write_text('@prefix bh: <urn:blue-harness:> . <urn:blue-harness:domain-rule:MARKET-01> bh:ruleId "MARKET-01" .')
        key = graph.propose(record, candidate_file, "knowledge", "project")
        view = graph.review_candidate(record, key)
        self.assertTrue(view["comparison"]["all_duplicate"])
        graph.approve(record, key, "기존 규칙 재사용")
        self.assertFalse((graph.layer_path(record, "project", "knowledge") / (key + ".ttl")).exists())
        candidate_file.write_text('@prefix bh: <urn:blue-harness:> . <urn:blue-harness:domain-rule:MARKET-01> bh:check "Contradictory rule" .')
        key = graph.propose(record, candidate_file, "knowledge", "project")
        checked = graph.review_candidate(record, key)
        self.assertTrue(checked["comparison"]["core_rule_conflict"])
        with self.assertRaisesRegex(ValueError, "Core invariant"):
            graph.approve(record, key)
        candidate_file.write_text('@prefix bh: <urn:blue-harness:> . <urn:example:other> bh:ruleId "MARKET-01"; bh:check "Different rule" .')
        key = graph.propose(record, candidate_file, "knowledge", "project")
        comparison = graph.compare_candidate(record, graph.revision(graph.database(record), key))
        self.assertTrue(comparison["related_rules"])
        self.assertTrue(comparison["core_rule_conflict"])

    def test_pr_candidate_and_integration(self):
        code = repo(self.root / "repo")
        registered = self.register("alpha", [code])
        base = profiles.git(code, "rev-parse", "HEAD")
        old = graph.observe(registered, "r0", base)
        profiles.git(code, "checkout", "-b", "feature")
        (code / "feature.py").write_text("def changed():\n    return False\n")
        profiles.git(code, "add", ".")
        profiles.git(code, "commit", "-m", "changed")
        head = profiles.git(code, "rev-parse", "HEAD")
        result = graph.pr_candidate(registered, code, base, head)
        self.assertIn("candidate", result["revisions"])
        with graph.database(registered) as db:
            self.assertEqual(dict(db.execute("SELECT slot,id FROM heads"))["observed:r0"], old)
        with self.assertRaises(ValueError):
            graph.observe(registered, "r0", head)
        profiles.git(code, "checkout", "main")
        profiles.git(code, "merge", "--ff-only", "feature")
        new = graph.observe(registered, "r0", head)
        self.assertNotEqual(old, new)
        with self.assertRaises(ValueError):
            graph.observe(registered, "r0", base)

    def test_pr_revalidates_approved_code_evidence(self):
        code = repo(self.root / "repo")
        other = repo(self.root / "other")
        registered = self.register("alpha", [code, other])
        graph.approve(registered, graph.scan(registered))
        base = profiles.git(code, "rev-parse", "HEAD")
        graph.observe(registered, "r0", base)
        graph.observe(registered, "r1", profiles.git(other, "rev-parse", "HEAD"))
        spec = Path(registered["specs"]["spec"]["path"])
        source = code / "feature.py"
        payload = {"turtle": """
@prefix bh: <urn:blue-harness:> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
bh:checkout a bh:Feature ; rdfs:label "Checkout" ; bh:implementedBy bh:code .
bh:code a bh:Implementation .
bh:test a bh:Test ; bh:tests bh:checkout .
""", "evidence": [
            dict(node=graph.NS + node, source_id=source_id, path=str(path), locator="L1",
                 sha256=graph.digest(path.read_bytes()), revision=rev, label=label)
            for node, source_id, path, rev, label in (
                ("checkout", "spec", spec, "working-copy", "# Checkout"),
                ("code", "r0", source, base, "def checkout():"),
                ("test", "r0", source, base, "def checkout():"))]}
        graph.approve(registered, graph.semantic_candidate(registered, payload))
        self.assertTrue(graph.evaluate(registered, "validate")["conforms"])
        profiles.git(code, "checkout", "-b", "feature")
        (code / "unrelated.txt").write_text("unrelated")
        profiles.git(code, "add", ".")
        profiles.git(code, "commit", "-m", "unrelated")
        unchanged = graph.pr_candidate(registered, code, base, profiles.git(code, "rev-parse", "HEAD"))
        self.assertTrue(unchanged["conforms"])
        self.assertEqual(unchanged["status"], "ok")
        source.write_text("def checkout():\n    return False\n")
        profiles.git(code, "add", ".")
        profiles.git(code, "commit", "-m", "change implementation")
        modified = graph.pr_candidate(registered, code, base, profiles.git(code, "rev-parse", "HEAD"))
        self.assertFalse(modified["conforms"])
        self.assertTrue(all(e["verification"] == "changed" for e in modified["revalidation_candidates"]))
        source.unlink()
        profiles.git(code, "add", "-u")
        profiles.git(code, "commit", "-m", "delete implementation")
        head = profiles.git(code, "rev-parse", "HEAD")
        changed = graph.pr_candidate(registered, code, base, head)
        self.assertFalse(changed["conforms"])
        self.assertEqual(changed["status"], "incomplete")
        self.assertIn("observed:r1", changed["revisions"])
        self.assertEqual(changed["evaluated_code_commits"],
                         {"r0": head, "r1": profiles.git(other, "rev-parse", "HEAD")})
        self.assertEqual({e["node"] for e in changed["revalidation_candidates"]},
                         {graph.NS + "code", graph.NS + "test"})
        self.assertNotIn("No observed revision for r0", changed["limitations"])
        search = graph.evaluate(registered, "search", "Checkout", candidate=changed["revisions"]["candidate"])
        feature = next(m for m in search["matches"] if m["node"] == graph.NS + "checkout")
        self.assertIn(graph.NS + "implementedBy", feature["missing_candidates"])
        self.assertIn(graph.NS + "testedBy", feature["missing_candidates"])
        self.assertTrue(graph.evaluate(registered, "validate")["conforms"])
        profiles.git(code, "checkout", "main")
        profiles.git(code, "merge", "--ff-only", "feature")
        graph.observe(registered, "r0", head)
        self.assertFalse(graph.evaluate(registered, "validate")["conforms"])

    def test_coverage_requires_verified_code_and_target_type(self):
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        expected = graph.approve(record, graph.scan(record))
        sha = profiles.git(code, "rev-parse", "HEAD")
        observed = graph.observe(record, "r0", sha)
        with graph.database(record) as db:
            spec_proof = graph.revision(db, expected)["evidence"][0]["node"] + ":evidence"
            code_proof = graph.revision(db, observed)["evidence"][0]["node"] + ":evidence"
        prefix = "@prefix bh: <urn:blue-harness:> .\n"
        feature = f"bh:checkout a bh:Feature ; bh:hasEvidence <{spec_proof}> ; bh:implementedBy bh:code ; bh:testedBy bh:test .\n"
        ttl = self.root / "coverage.ttl"
        for declarations in ("", "bh:code a bh:Implementation . bh:test a bh:Test .",
                             f"bh:code a bh:Test ; bh:hasEvidence <{code_proof}> . bh:test a bh:Implementation ; bh:hasEvidence <{code_proof}> .",
                             f"bh:code a bh:Implementation ; bh:hasEvidence <{spec_proof}> . bh:test a bh:Test ; bh:hasEvidence <{spec_proof}> ."):
            with self.subTest(declarations=declarations):
                ttl.write_text(prefix + feature + declarations)
                candidate = graph.propose(record, ttl, "knowledge", "project")
                result = graph.evaluate(record, "validate", candidate=candidate)
                self.assertFalse(result["conforms"])
                self.assertFalse(result["shacl_conforms"])
                self.assertEqual({item["target"] for item in result["coverage_candidates"]},
                                 {graph.NS + "code", graph.NS + "test"})
        spec = Path(record["specs"]["spec"]["path"])
        payload = {"turtle": prefix + feature, "evidence": [dict(
            node=graph.NS + "checkout", source_id="spec", path=str(spec), locator="L1",
            sha256=graph.digest(spec.read_bytes()), revision="working-copy", label="# Checkout")]}
        candidate = graph.semantic_candidate(record, payload)
        result = graph.evaluate(record, "validate", candidate=candidate)
        self.assertFalse(result["conforms"])
        self.assertEqual(len(result["coverage_candidates"]), 2)
        graph.approve(record, candidate)
        self.assertFalse(graph.evaluate(record, "validate")["conforms"])
        ttl.write_text(prefix + feature + f"bh:code a bh:Implementation ; bh:hasEvidence <{code_proof}> . "
                       f"bh:test a bh:Test ; bh:hasEvidence <{code_proof}> .")
        candidate = graph.propose(record, ttl, "knowledge", "project")
        self.assertTrue(graph.evaluate(record, "validate", candidate=candidate)["conforms"])

    def test_orca_brief_pins_actual_task_and_scope(self):
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        graph.approve(record, graph.scan(record))
        cmd = [sys.executable, str(SCRIPTS / "blue.py"), "workflow", "brief",
               "implementation", "--step", "preflight", "--task", "Checkout", "--run-id", "example"]
        result = json.loads(subprocess.check_output(cmd, cwd=code, text=True))
        self.assertEqual(result["profile_scope"]["profile_id"], "alpha")
        first = result["graph_context"]
        self.assertTrue(first["matches"])
        cmd[cmd.index("Checkout")] = "Changed task"
        second = json.loads(subprocess.check_output(cmd, cwd=code, text=True))["graph_context"]
        self.assertEqual(first, second)
        env = {key: value for key, value in os.environ.items() if key not in
               {"BLUE_HARNESS_CHILD", "BLUE_HARNESS_OBSERVER", profiles.SCOPE_ENV}}
        cli = [sys.executable, str(SCRIPTS / "blue.py")]
        subprocess.run([*cli, "workflow", "notify", "off"], cwd=code, env=env, check=True, capture_output=True)
        subprocess.run([*cli, "workflow", "announce", "implementation", "--step", "preflight",
                        "--run-id", "example", "--dispatch", "d1", "--runtime", "codex", "--event", "started",
                        "--task", "Checkout"], cwd=code, env=env, check=True, capture_output=True)
        with graph.database(record) as db:
            pinned = json.loads(db.execute("SELECT result FROM pins WHERE run='orca:example'").fetchone()[0])
        self.assertEqual(pinned["result_id"], first["result_id"])

    def test_registered_role_and_local_workflow(self):
        code = repo(self.root / "repo")
        record = self.register("alpha", [code])
        graph.approve(record, graph.scan(record))
        spec = Path(record["specs"]["spec"]["path"])
        payload = {"status": "ok", "summary": "fixture verified", "graph_candidate": {
            "turtle": '@prefix bh: <urn:blue-harness:> . bh:checkout a bh:Feature .',
            "evidence": [dict(node=graph.NS + "checkout", source_id="spec", path=str(spec),
                              locator="L1", sha256=graph.digest(spec.read_bytes()), revision="working-copy",
                              label="# Checkout")]}}
        fake = self.root / "bin"
        fake.mkdir()
        prompt_path = self.root / "prompt.txt"
        executable = fake / "codex"
        executable.write_text("#!" + sys.executable + "\n"
                              "import os,sys,pathlib,json\n"
                              "prompt=sys.stdin.read()\n"
                              "pathlib.Path(os.environ['EXAMPLE_PROMPT']).write_text(prompt)\n"
                              "payload=json.loads(" + repr(json.dumps(payload)) + ")\n"
                              "for line in prompt.splitlines():\n"
                              " if line.startswith('{\"task\"'):\n"
                              "  context=json.loads(line); contract=context.get('impact_contract',{})\n"
                              "  if contract.get('mode')=='assess':\n"
                              "   disposition='unresolved' if os.environ.get('EXAMPLE_UNRESOLVED') else 'affected'\n"
                              "   payload['impact_assessment']=[dict(id=key,disposition=disposition,reason='fixture',evidence='spec.md:L1',checks=['checkout']) for key in contract['required']]\n"
                              "print(json.dumps(payload))\n")
        executable.chmod(0o755)
        env = {key: value for key, value in os.environ.items() if key not in
               {"BLUE_HARNESS_CHILD", "BLUE_HARNESS_OBSERVER", profiles.SCOPE_ENV}}
        env.update(PATH=str(fake) + os.pathsep + env["PATH"], EXAMPLE_PROMPT=str(prompt_path))
        cli = [sys.executable, str(SCRIPTS / "blue.py")]
        role = subprocess.run([*cli, "run", "backend", "--runtime", "codex", "--task", "Checkout"],
                              cwd=code, env=env, capture_output=True, text=True)
        self.assertEqual(role.returncode, 0, role.stderr)
        self.assertIn("graph_context", prompt_path.read_text())
        analysis_role = subprocess.run([*cli, "run", "preflight", "--runtime", "codex", "--task", "Checkout"],
                                       cwd=code, env=env, capture_output=True, text=True)
        self.assertEqual(analysis_role.returncode, 0, analysis_role.stderr)
        self.assertEqual(json.loads(analysis_role.stdout), payload)
        with graph.database(record) as db:
            self.assertTrue(any(graph.revision(db, row[0])["metadata"].get("analysis_role") == "preflight"
                                for row in db.execute("SELECT id FROM revisions")))
        start = subprocess.run([*cli, "workflow", "start", "investigation", "--host", "codex", "--task", "Checkout"],
                               cwd=code, env=env, capture_output=True, text=True)
        self.assertEqual(start.returncode, 0, start.stderr)
        profiles.pin(record, code)
        import workflow
        with workflow.database(code) as db:
            key = db.execute("SELECT id FROM runs").fetchone()[0]
            saved = workflow.load(db, key)
        self.assertEqual(saved["state"], "completed")
        blocked_run = subprocess.run([*cli, "workflow", "start", "investigation", "--host", "codex", "--task", "Checkout"],
                                     cwd=code, env=dict(env, EXAMPLE_UNRESOLVED="1"), capture_output=True, text=True)
        self.assertEqual(blocked_run.returncode, 0, blocked_run.stderr)
        blocked_id = json.loads(blocked_run.stdout)["id"]
        with workflow.database(code) as db:
            blocked_state = workflow.load(db, blocked_id)
        self.assertEqual(blocked_state["state"], "waiting")
        self.assertEqual(blocked_state["history"][-1]["status"], "blocked")
        self.assertIn("미해결 영향", blocked_state["history"][-1]["summary"])
        self.assertEqual(saved["graph_context"]["result_id"], saved["history"][0]["graph_result_id"])
        self.assertEqual(saved["profile_scope"]["profile_id"], "alpha")
        self.assertIn("graph_candidate", prompt_path.read_text())
        analysis = saved["history"][0]["graph_analysis"]
        self.assertEqual(analysis["status"], "candidate")
        with graph.database(record) as db:
            self.assertEqual(graph.revision(db, analysis["revision"])["metadata"]["analysis_run"], key)
            self.assertIsNone(db.execute("SELECT 1 FROM approvals WHERE id=?", (analysis["revision"],)).fetchone())
        result_path = self.root / "worker-result.json"
        brief = json.loads(subprocess.check_output([*cli, "workflow", "brief", "investigation", "--step", "diagnose",
             "--run-id", "semantic", "--task", "Checkout"], cwd=code, env=env, text=True))
        payload["impact_assessment"] = [dict(id=key, disposition="affected", reason="fixture", evidence="spec.md:L1", checks=["checkout"])
                                        for key in brief["impact_contract"]["required"]]
        self.assertTrue(payload["impact_assessment"])
        blocked = dict(payload, impact_assessment=[dict(item, disposition="unresolved") for item in payload["impact_assessment"]])
        result_path.write_text(json.dumps(blocked))
        rejected = subprocess.run([*cli, "workflow", "announce", "investigation", "--step", "diagnose",
                                   "--run-id", "semantic", "--dispatch", "d1", "--runtime", "codex",
                                   "--event", "completed", "--project", ".", "--task", "Checkout", "--result-file", str(result_path)],
                                  cwd=code, env=env, capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("미해결 영향", rejected.stderr)
        self.assertIsNone(graph.load_impact(record, "orca:semantic"))
        missing = subprocess.run([*cli, "workflow", "announce", "investigation", "--step", "diagnose",
                                  "--run-id", "semantic", "--dispatch", "d1", "--runtime", "codex",
                                  "--event", "completed", "--task", "Checkout"],
                                 cwd=code, env=env, capture_output=True, text=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("--result-file", missing.stderr)
        result_path.write_text(json.dumps(payload))
        announce = subprocess.run([*cli, "workflow", "announce", "investigation", "--step", "diagnose",
                                   "--run-id", "semantic", "--dispatch", "d1", "--runtime", "codex",
                                   "--event", "completed", "--project", ".", "--task", "Checkout", "--result-file", str(result_path)],
                                  cwd=code, env=env, capture_output=True, text=True)
        self.assertEqual(announce.returncode, 0, announce.stderr)
        with graph.database(record) as db:
            self.assertTrue(any(graph.revision(db, row[0])["metadata"].get("analysis_run") == "orca:semantic"
                                for row in db.execute("SELECT id FROM revisions")))

        self.assertTrue(Path(saved["task_folder"]).exists())



if __name__ == "__main__":
    unittest.main()
