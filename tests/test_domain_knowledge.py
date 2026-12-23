import importlib.util
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import domain_knowledge


@unittest.skipUnless(importlib.util.find_spec("rdflib") and importlib.util.find_spec("pyshacl"), "optional RDF engine")
class DomainKnowledgeTest(unittest.TestCase):
    def test_catalogue_review_and_selected_price_rule(self):
        import rdflib as r
        import pyshacl
        root = SCRIPTS.parent / "ontology/domains"
        graph = r.Graph().parse(root / "domain-rules.ttl", format="turtle")
        shapes = r.Graph().parse(root / "domain-shapes.ttl", format="turtle")
        self.assertGreaterEqual(len(set(graph.subjects(r.RDF.type, r.URIRef(domain_knowledge.NS + "DomainCheck")))), 100)
        self.assertTrue(pyshacl.validate(graph, shacl_graph=shapes)[0])
        checks = domain_knowledge.select(graph, "판매자가 상품 가격을 변경했을 때 장바구니", [])
        self.assertIn("MARKET-01", [item["rule_id"] for item in checks])
        self.assertTrue(all(item["sources"] for item in checks))
        self.assertEqual(domain_knowledge.select(graph, "unrelated-fictional-task", []), [])

    def test_mapped_refund_cannot_exceed_original_refundable_amount(self):
        import rdflib as r
        import pyshacl
        ns = r.Namespace(domain_knowledge.NS)
        root = SCRIPTS.parent / "ontology/domains"
        shapes = r.Graph().parse(root / "domain-shapes.ttl", format="turtle")
        facts = r.Graph()
        node = ns.exampleRefund
        facts.add((node, r.RDF.type, ns.RefundAggregate))
        facts.add((node, ns.refundedAmount, r.Literal("120", datatype=r.XSD.decimal)))
        facts.add((node, ns.refundableAmount, r.Literal("100", datatype=r.XSD.decimal)))
        self.assertFalse(pyshacl.validate(facts, shacl_graph=shapes)[0])
        facts.set((node, ns.refundedAmount, r.Literal("50", datatype=r.XSD.decimal)))
        self.assertTrue(pyshacl.validate(facts, shacl_graph=shapes)[0])
