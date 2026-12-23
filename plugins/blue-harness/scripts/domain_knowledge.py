"""Select reusable, conditional domain checks without treating them as company policy."""
import re

NS = "urn:blue-harness:"
RULE_NS = NS + "domain-rule:"


def select(graph, task, matches):
    import rdflib as rdf
    ns = rdf.Namespace(NS)
    sources = rdf.Namespace("http://purl.org/dc/terms/")
    terms = " ".join([task, *(item["label"] for item in matches)]).casefold()
    direct = task.casefold()
    text_tokens = set(re.findall(r"\w+", terms))
    direct_tokens = set(re.findall(r"\w+", direct))
    types = {kind for item in matches for kind in graph.objects(rdf.URIRef(item["node"]), rdf.RDF.type)}
    selected = []
    for rule in graph.subjects(rdf.RDF.type, ns.DomainCheck):
        aliases = [str(alias).casefold() for alias in graph.objects(rule, ns.alias)]
        def present(alias, text, tokens):
            # Korean compounds can contain domain words; English tokens must match as words.
            return (alias in text if re.search(r"[가-힣]", alias) or " " in alias else alias in tokens)
        direct_score = sum(present(alias, direct, direct_tokens) for alias in aliases)
        related_score = sum(present(alias, terms, text_tokens) for alias in aliases)
        typed = bool(set(graph.objects(rule, ns.appliesTo)) & types)
        if not related_score and not typed:
            continue
        selected.append((direct_score * 10 + related_score + (10 if typed else 0), {
            "node": str(rule), "rule_id": str(graph.value(rule, ns.ruleId)),
            "label": str(graph.value(rule, ns.check)), "condition": str(graph.value(rule, ns.condition)),
            "case": str(graph.value(rule, ns.case)), "domain": str(graph.value(rule, ns.domain)),
            "sources": sorted(str(source) for source in graph.objects(rule, sources.source)),
        }))
    return [item for _, item in sorted(selected, key=lambda pair: (-pair[0], pair[1]["rule_id"]))]
