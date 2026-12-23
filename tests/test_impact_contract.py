import sys
from contextlib import ExitStack
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"))
import impact_contract
import workflow


class KnowledgeImpactTest(unittest.TestCase):
    def setUp(self):
        self.graph = {"result_id": "abc", "status": "ok", "matches": [
            {"node": "urn:membership", "label": "회원탈퇴"},
            {"node": "urn:reservation", "label": "예약", "path": [{"predicate": "affects"}]},
            {"node": "urn:payment", "label": "정산", "missing_candidates": ["test"]}]}
        self.contract = impact_contract.prepare(self.graph, None, "preflight", "preflight")

    def test_scope_is_assessed_once_and_design_extends_it(self):
        ids = self.contract["required"]
        outcomes = [dict(id=key, disposition="affected", reason="예약 취소 정책", evidence="spec.md:L12",
                         checks=["탈퇴 시 취소 여부 검증"]) for key in ids]
        with self.assertRaisesRegex(ValueError, "누락"):
            impact_contract.apply(self.contract, dict(status="ok", impact_assessment=outcomes[:-1]))
        plan = impact_contract.apply(self.contract, dict(status="ok", impact_assessment=outcomes))
        design = impact_contract.prepare(None, plan, "architect", "implementation-design")
        self.assertEqual(design["required"], ids)
        designed = impact_contract.apply(design, dict(status="ok", impact_verification=[
            dict(id=key, outcome="covered", evidence="API 계약 §3") for key in ids], impact_discoveries=[
            dict(label="포인트", evidence="spec.md:L20", reason="포인트 회수", checks=["잔여 포인트 검증"])]))
        qa = impact_contract.prepare(None, designed, "qa", "qa")
        self.assertEqual(len(qa["required"]), 4)
        with self.assertRaises(ValueError):
            impact_contract.apply(qa, dict(status="ok", impact_verification=[
                dict(id=key, outcome="verified", evidence="test run passed") for key in ids]))
        verified = impact_contract.apply(qa, dict(status="ok", impact_verification=[
            dict(id=key, outcome="verified", evidence="test run passed") for key in qa["required"]]))
        self.assertEqual(len(verified["verified"]), 4)

    def test_incomplete_graph_falls_back_to_source_and_exclusion_needs_evidence(self):
        incomplete = impact_contract.prepare({"status": "unavailable"}, None, "architect", "design")
        self.assertFalse(incomplete["required"])
        self.assertIn("원문", impact_contract.prompt(incomplete))
        with self.assertRaises(ValueError):
            impact_contract.apply(self.contract, dict(status="ok", impact_assessment=[
                dict(id=key, disposition="excluded", reason="irrelevant", evidence="") for key in self.contract["required"]]))

    def test_unresolved_required_impact_prevents_success(self):
        outcomes = [dict(id=key, disposition="unresolved", reason="원문 미확인",
                         evidence="spec.md:L12", checks=["예약 정책 확인"]) for key in self.contract["required"]]
        for status in ("ok", "already_implemented"):
            with self.assertRaises(impact_contract.UnresolvedImpact) as failure:
                impact_contract.apply(self.contract, dict(status=status, impact_assessment=outcomes))
            self.assertEqual(impact_contract.unresolved_ids(failure.exception.plan), self.contract["required"])

    def test_parallel_join_validates_and_accumulates_worker_discoveries_on_resume(self):
        assessments = [dict(id=key, disposition="affected", reason="policy", evidence="spec.md:L12",
                            checks=["check policy"]) for key in self.contract["required"]]
        plan = impact_contract.apply(self.contract, dict(status="ok", impact_assessment=assessments))
        run = dict(id="fixture", graph_context=self.graph, knowledge_impact=plan,
                   parallel=dict(tasks={"backend": {"role": "backend"}, "frontend": {"role": "frontend"}},
                                 jobs={"backend": "first", "frontend": "second"}))
        shared = dict(label="Cancellation", evidence="spec.md:L20", reason="policy", checks=["cancel"])
        unique = dict(label="Refund", evidence="spec.md:L25", reason="policy", checks=["refund"])
        results = {
            "first": dict(status="ok", summary="backend", impact_discoveries=[shared]),
            "second": dict(status="ok", summary="frontend", impact_discoveries=[dict(label="invalid")]),
        }
        source = Path.cwd()
        with patch.object(workflow, "destination", return_value=(source, None)), \
             patch.object(workflow, "checkout", return_value=source), \
             patch.object(workflow, "dispatch_roles"), \
             patch.object(workflow.parallel_work, "result_if_ready", side_effect=lambda root, run, key: results[key]), \
             patch.object(workflow.parallel_work, "integrate") as integrate, ExitStack() as locks:
            blocked = workflow.join_roles(None, source, run, {}, locks, {source})
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(run["parallel"]["retry_role"], "frontend")
            self.assertEqual(run["knowledge_impact"], plan)
            integrate.assert_not_called()
            # Resume keeps the completed lane and replaces the invalid worker result.
            run["parallel"].pop("retry_role")
            run["parallel"]["jobs"]["frontend"] = "retried"
            results["retried"] = dict(status="ok", summary="frontend",
                                      impact_discoveries=[dict(shared, checks=["cancel", "cancel twice"]), unique])
            joined = workflow.join_roles(None, source, run, {}, locks, {source})
            integrate.assert_called_once()
        self.assertEqual(joined["status"], "ok")
        self.assertEqual(joined["knowledge_impact"], run["knowledge_impact"])
        entries = joined["knowledge_impact"]["entries"]
        self.assertEqual([item["label"] for item in entries if item.get("discovered")], ["Cancellation", "Refund"])
        self.assertEqual(next(item["checks"] for item in entries if item["label"] == "Cancellation"),
                         ["cancel", "cancel twice"])
        for role in ("reviewer", "qa"):
            contract = impact_contract.prepare(self.graph, run["knowledge_impact"], role, role)
            self.assertEqual(set(contract["required"]), {item["id"] for item in entries})
