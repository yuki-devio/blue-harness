"""Versioned, local-only RDF knowledge and evidence for registered services."""
import ast
from contextlib import closing
import hashlib
import getpass
from html import escape
from html.parser import HTMLParser
import json
import os
from collections import deque
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

import profiles
import domain_knowledge

ONTOLOGY = Path(__file__).resolve().parents[1] / "ontology"
NS = "urn:blue-harness:"


def engine():
    try:
        import rdflib
        import owlrl
        import pyshacl
    except ImportError as exc:
        raise ValueError(f"Optional RDF engine unavailable. Install with {sys.executable} -m pip install -r {ONTOLOGY / 'requirements.txt'}") from exc
    return rdflib, owlrl, pyshacl


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def parse(data):
    rdf, _, _ = engine()
    graph = rdf.Graph()
    try:
        graph.parse(data=data, format="turtle", publicID=NS)
    except Exception as exc:
        raise ValueError(f"Invalid Turtle: {exc}") from exc
    if any(graph.triples((None, rdf.OWL.imports, None))):
        raise ValueError("OWL imports are disabled; propose local Turtle explicitly.")
    # SHACL extensions can execute arbitrary code or access external services.
    for _, predicate, obj in graph:
        if str(predicate) in {"http://www.w3.org/ns/shacl#" + key for key in
                             ("sparql", "js", "jsLibrary", "rule", "select", "ask", "construct")}:
            raise ValueError("Only declarative local SHACL shapes are supported.")
    return graph


def write_text(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def base(record):
    return profiles.project_path(record["profile_id"], record["project_id"]) / "graphs"


def database(record):
    db = sqlite3.connect(str(profiles.checked(base(record) / "index.sqlite3")), timeout=30)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS revisions(id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS heads(slot TEXT PRIMARY KEY, id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, approved_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS approval_details(id TEXT PRIMARY KEY, approved_by TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS pins(run TEXT PRIMARY KEY, result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS extraction_cache(key TEXT PRIMARY KEY, revision TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS impact_plans(run TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS integration_pending(repository TEXT PRIMARY KEY, ref TEXT NOT NULL,
            base TEXT NOT NULL, head TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS integration_reviews(id TEXT PRIMARY KEY, repository TEXT NOT NULL,
            ref TEXT NOT NULL, head TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    return db


def store(record, kind, data, evidence, metadata, activate=None, approval=None):
    parse(data)
    manifest = dict(kind=kind, turtle=data, evidence=evidence, metadata=metadata)
    key = digest(canonical(manifest).encode())
    path = profiles.checked(base(record) / kind / (key + ".ttl"))
    evidence_path = profiles.checked(base(record) / "evidence" / (key + ".json"))
    # The index is authoritative. A failed pre-commit write leaves only unreferenced objects.
    with closing(database(record)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if activate and kind == "observed":
            repo = record["repositories"][metadata["repo_id"]]
            check_repository(repo)
            row = db.execute("SELECT id FROM heads WHERE slot=?", (activate,)).fetchone()
            if row:
                old = revision(db, row[0])["metadata"]["commit"]
                if subprocess.run(["git", "-C", repo["path"], "merge-base", "--is-ancestor", old,
                                   metadata["commit"]], capture_output=True).returncode:
                    raise ValueError("Observed revision would regress or diverge from the current integrated revision.")
                if old != metadata["commit"]:
                    pending = db.execute("SELECT base FROM integration_pending WHERE repository=?",
                                         (metadata["repo_id"],)).fetchone()
                    review_base = integration_base(db, metadata["repo_id"], repo["integration_ref"], repo,
                                                   pending[0] if pending else old)
                    db.execute("INSERT OR REPLACE INTO integration_pending VALUES (?,?,?,?)",
                               (metadata["repo_id"], repo["integration_ref"], review_base,
                                metadata["commit"]))
        if not path.exists():
            write_text(path, data)
        if path.read_text(encoding="utf-8") != data:
            raise ValueError("Immutable graph object differs from its digest.")
        if not evidence_path.exists():
            profiles.write(evidence_path, evidence)
        if profiles.read(evidence_path) != evidence:
            raise ValueError("Immutable evidence differs from its digest.")
        db.execute("INSERT OR IGNORE INTO revisions VALUES (?,?)", (key, canonical(manifest)))
        if activate:
            previously_approved = approval and db.execute("SELECT 1 FROM approvals WHERE id=?", (approval,)).fetchone()
            if not previously_approved:
                db.execute("INSERT OR REPLACE INTO heads VALUES (?,?)", (activate, key))
        if approval:
            db.execute("INSERT OR IGNORE INTO approvals(id) VALUES (?)", (approval,))
    return key


def revision(db, key):
    row = db.execute("SELECT data FROM revisions WHERE id=?", (key,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown graph revision: {key}")
    item = json.loads(row[0])
    if digest(canonical(item).encode()) != key:
        raise ValueError("Graph revision content does not match its ID.")
    return item


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []

    def handle_starttag(self, tag, attrs):
        anchor = dict(attrs).get("id")
        if anchor:
            self.items.append((f"#{anchor}", anchor))


def fragments(path, data):
    suffix = Path(path).suffix.lower()
    if suffix not in {".md", ".markdown", ".html", ".htm", ".py"}:
        return [], "unsupported-symbol-extraction"
    text = data.decode("utf-8", errors="replace")
    if suffix in {".md", ".markdown"}:
        headings = []
        fence = None
        for number, line in enumerate(text.splitlines(), 1):
            marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if marker:
                symbol = marker.group(1)[0]
                if fence is None:
                    fence = symbol
                elif fence == symbol:
                    fence = None
            elif fence is None:
                heading = re.match(r"^ {0,3}#{1,6}\s+(.+)", line)
                if heading:
                    headings.append((f"L{number}", heading.group(1)))
        return headings, "markdown-heading"
    if suffix in {".html", ".htm"}:
        parser = Anchors()
        parser.feed(text)
        return parser.items, "html-anchor"
    if suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return [], "python-parse-error"
        return [(f"L{node.lineno}", node.name) for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))], "python-ast"
    return [], "unsupported-symbol-extraction"


def serialized(graph):
    # Deterministic triples for auto-extraction (which uses only named nodes).
    return "\n".join(sorted(" ".join(term.n3() for term in triple) + " ." for triple in graph)) + "\n"


def extract(sources, kind):
    rdf, _, _ = engine()
    ns = rdf.Namespace(NS)
    graph = rdf.Graph()
    evidence = []
    for source_id, path, data, commit in sources:
        sha = digest(data)
        items, method = fragments(path, data)
        for locator, label, extraction in [("file", Path(path).name, "file"), *[
                (locator, label, method) for locator, label in items]]:
            item = dict(source_id=source_id, path=path, locator=locator, sha256=sha,
                        revision=commit or "working-copy", method=extraction, label=label)
            node = rdf.URIRef(NS + "fragment:" + digest(canonical(item).encode()))
            proof = rdf.URIRef(str(node) + ":evidence")
            graph.add((node, rdf.RDF.type, ns.SourceFragment))
            graph.add((node, rdf.RDF.type, ns.SpecFragment if kind == "expected" else ns.CodeFragment))
            graph.add((node, rdf.RDFS.label, rdf.Literal(label)))
            graph.add((node, ns.hasEvidence, proof))
            graph.add((proof, rdf.RDF.type, ns.Evidence))
            for name, value in item.items():
                graph.add((proof, ns[name], rdf.Literal(value)))
            evidence.append(dict(item, node=str(node), extraction_coverage=method))
    return serialized(graph), evidence


def spec_paths(record):
    """Inventory only registered roots; do not traverse symbolic links or Git metadata."""
    others = list(profiles.other_projects(record))
    for key, spec in sorted(record["specs"].items()):
        root = Path(spec["path"])
        profiles.check_spec_scope(record, root, others)
        if root.resolve() != root:
            continue
        if spec.get("kind") != "directory":
            if root.is_file():
                yield key, root
            continue
        for folder, dirs, files in os.walk(root, followlinks=False):
            folder = Path(folder)
            dirs[:] = sorted(name for name in dirs if name != ".git" and not (folder / name).is_symlink())
            for name in sorted(files):
                path = folder / name
                if path.suffix.lower() in {".md", ".markdown", ".html", ".htm"} and not path.is_symlink() and path.is_file():
                    profiles.check_spec_scope(record, path, others)
                    yield key, path


def spec_sources(record):
    for key, path in spec_paths(record):
        data = profiles.checked(path).read_bytes()
        commit = None
        try:
            root, _ = profiles.repository(path.parent)
            head = profiles.git(root, "rev-parse", "HEAD")
            if git_bytes(str(root), "show", head + ":" + path.relative_to(root).as_posix()) == data:
                commit = head
        except (ValueError, OSError):
            pass
        yield key, str(path), data, commit


def check_repository(repo):
    if str(profiles.repository(repo["path"])[1]) != repo["common_dir"]:
        raise ValueError("Registered repository identity changed.")


def inventory(record, spec_data=None):
    sources = {}
    for key, path, data, commit in (spec_sources(record) if spec_data is None else spec_data):
        sources[path] = dict(source_id=key, sha256=digest(data), revision=commit or "working-copy",
                             extraction=fragments(path, data)[1])
    roots = {}
    for key, spec in record["specs"].items():
        path = Path(spec["path"])
        exists = path.is_dir() if spec.get("kind") == "directory" else path.is_file()
        roots[key] = dict(spec, available=exists and path.resolve() == path)
    repositories = {}
    checkout = profiles.pinned_checkout()
    try:
        active, common = profiles.repository(checkout) if checkout else (None, None)
    except (ValueError, OSError):
        active, common = None, None
    for key, repo in record["repositories"].items():
        try:
            check_repository(repo)
            location = str(active) if str(common) == repo["common_dir"] else repo["path"]
            head = profiles.git(location, "rev-parse", "HEAD")
            integrated = profiles.git(repo["path"], "rev-parse", repo["integration_ref"])
            entries = git_bytes(repo["path"], "ls-tree", "-r", "-z", head).split(b"\0")
            paths = []
            for entry in entries:
                if entry.startswith((b"100644 blob ", b"100755 blob ")):
                    paths.append(entry.split(b"\t", 1)[1].decode(errors="replace"))
            status = git_bytes(location, "status", "--porcelain", "-z")
            repositories[key] = dict(repo, checkout_path=location, head=head, integrated=integrated,
                                     paths=paths, working_changes=status.decode(errors="replace").split("\0")[:-1])
        except (OSError, ValueError) as exc:
            repositories[key] = dict(repo, unavailable=str(exc))
    return dict(spec_roots=roots, spec_files=sources, repositories=repositories)


def code_extraction(record, repo_id, repo, commit):
    check_repository(repo)
    key = digest(canonical([repo_id, commit, digest(Path(__file__).read_bytes())]).encode())
    with closing(database(record)) as db:
        row = db.execute("SELECT revision FROM extraction_cache WHERE key=?", (key,)).fetchone()
        if row:
            item = revision(db, row[0])
            return row[0], item["turtle"], item["evidence"]
    data, evidence = extract(code_sources(repo_id, repo, commit), "candidate")
    value = store(record, "candidate", data, evidence,
                  dict(target="discovery-code", repo_id=repo_id, commit=commit))
    with closing(database(record)) as db, db:
        db.execute("INSERT OR IGNORE INTO extraction_cache VALUES (?,?)", (key, value))
    return value, data, evidence


def load_impact(record, run):
    if not run:
        return None
    with closing(database(record)) as db:
        row = db.execute("SELECT data FROM impact_plans WHERE run=?", (run,)).fetchone()
    return json.loads(row[0]) if row else None


def save_impact(record, run, plan):
    if not run or not plan:
        return
    with closing(database(record)) as db, db:
        db.execute("INSERT OR REPLACE INTO impact_plans VALUES (?,?)", (run, canonical(plan)))


def discovery(record):
    spec_data = list(spec_sources(record))
    report = inventory(record, spec_data)
    try:
        report["spec_candidate"] = scan(record, spec_data)
        report["code_candidates"] = {}
        for key, repo in report["repositories"].items():
            if repo.get("head"):
                report["code_candidates"][key] = code_extraction(record, key, repo, repo["head"])[0]
    except (ValueError, OSError) as exc:
        report["candidate_error"] = str(exc)
    return report


def git_bytes(repo, *args):
    process = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if process.returncode:
        raise ValueError(f"Git object unavailable: {args[0]}")
    return process.stdout


def code_sources(repo_id, repo, commit):
    root = repo["path"]
    entries = git_bytes(root, "ls-tree", "-r", "-z", commit).split(b"\0")
    for entry in entries:
        if not entry:
            continue
        info, name = entry.split(b"\t", 1)
        mode, kind, blob = info.split()
        if kind != b"blob" or mode == b"120000":
            continue
        path = name.decode("utf-8", errors="replace")
        yield repo_id, str(Path(root) / path), git_bytes(root, "cat-file", "blob", blob.decode()), commit


def is_spec_evidence(record, item):
    path = Path(item["path"])
    spec = record["specs"].get(item["source_id"])
    root = Path(spec["path"]) if spec else None
    return bool(root and (path == root or (spec.get("kind") == "directory" and root in path.parents
                                           and path.suffix.lower() in {".md", ".markdown", ".html", ".htm"}
                                           and ".git" not in path.relative_to(root).parts)))


def evidence_bytes(record, item, target):
    path = Path(item["path"])
    if is_spec_evidence(record, item):
        profiles.check_spec_scope(record, path)
        return profiles.checked(path).read_bytes()
    repo = record["repositories"][item["source_id"]]
    check_repository(repo)
    if not target:
        raise ValueError("No active code revision.")
    relative = path.relative_to(repo["path"]).as_posix()
    commit = commit_id(repo, target)
    mode = git_bytes(repo["path"], "ls-tree", commit, "--", relative)
    if not mode.startswith((b"100644 blob ", b"100755 blob ")):
        raise ValueError("Evidence must refer to a regular Git blob.")
    return git_bytes(repo["path"], "show", commit + ":" + relative)


def verify_evidence(record, item, commits=None, sources=None):
    if not all(item.get(key) for key in ("source_id", "path", "locator", "sha256", "revision", "method")):
        return dict(item, verification="unavailable", reason="Source evidence metadata is missing.")
    path = Path(item["path"])
    target = commits.get(item["source_id"]) if commits is not None else item["revision"]
    key = (item["source_id"], item["path"], target)
    try:
        if sources is None:
            data = evidence_bytes(record, item, target)
        else:
            if key not in sources:
                try:
                    sources[key] = evidence_bytes(record, item, target)
                except (ValueError, OSError, KeyError) as exc:
                    sources[key] = exc
            data = sources[key]
            if isinstance(data, Exception):
                raise data

        if digest(data) != item["sha256"]:
            return dict(item, verification="changed")
        if item.get("method") == "ai-analysis":
            match = re.fullmatch(r"L(\d+)(?:-L(\d+))?", item["locator"])
            lines = data.decode("utf-8", errors="replace").splitlines()
            if not match or not 1 <= int(match[1]) <= int(match[2] or match[1]) <= len(lines):
                return dict(item, verification="locator-mismatch")
            excerpt = "\n".join(lines[int(match[1])-1:int(match[2] or match[1])])
            if not item["label"] or item["label"] not in excerpt:
                return dict(item, verification="locator-mismatch")
        elif item["locator"] != "file" and (item["locator"], item["label"]) not in fragments(path, data)[0]:
            return dict(item, verification="locator-mismatch")
        return dict(item, verification="verified")
    except (ValueError, OSError, KeyError) as exc:
        return dict(item, verification="unavailable", reason=str(exc))


def inventory_roots(record):
    return {key: Path(spec["path"]).resolve() == Path(spec["path"]) and
            (Path(spec["path"]).is_dir() if spec.get("kind") == "directory" else Path(spec["path"]).is_file())
            for key, spec in record["specs"].items()}


def scan(record, sources=None):
    data, evidence = extract(spec_sources(record) if sources is None else sources, "expected")
    return store(record, "candidate", data, evidence, {"target": "expected", "spec_roots": inventory_roots(record)})


def commit_id(repo, value):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
        raise ValueError("Supply the full commit object ID.")
    check_repository(repo)
    return profiles.git(repo["path"], "rev-parse", "--verify", value + "^{commit}")


def observe(record, repo_id, commit):
    repo = record["repositories"][repo_id]
    commit = commit_id(repo, commit)
    ref = profiles.git(repo["path"], "rev-parse", "--verify", repo["integration_ref"] + "^{commit}")
    if subprocess.run(["git", "-C", repo["path"], "merge-base", "--is-ancestor", commit, ref]).returncode:
        raise ValueError("Commit has not been integrated into the registered ref.")
    _, data, evidence = code_extraction(record, repo_id, repo, commit)
    return store(record, "observed", data, evidence, dict(repo_id=repo_id, commit=commit, integration_ref=ref),
                 activate="observed:" + repo_id)


def candidate_scope(record, path, layer):
    path = Path(os.path.abspath(Path(path).expanduser()))
    profiles.checked(path)
    origin = profiles.detect(path)
    if origin is None and not path.exists():
        parent = next((parent for parent in path.parents if parent.is_dir()), None)
        if parent is not None:
            origin = profiles.detect(parent)
    owners = []
    if origin:
        owners.append((origin["profile_id"], origin["project_id"]))
    # Registry detection recognizes external Specs and Git repositories. Managed
    # knowledge and runtime files also have ownership, even outside those roots.
    managed = profiles.home() / "profiles"
    if managed in path.parents:
        parts = path.relative_to(managed).parts
        profile = parts[0]
        project = parts[2] if len(parts) >= 3 and parts[1] in {"projects", "runtime", "cache"} else None
        owners.append((profile, project))
    for profile, project in owners:
        if layer == "personal":
            if profile != "personal":
                raise ValueError("Create a generalized, independently sourced personal candidate outside the company project.")
        elif profile != record["profile_id"] or (layer == "project" and project is not None and project != record["project_id"]):
            raise ValueError("Candidate source belongs to a different profile or project.")
    return path


def candidate_source(record, path, layer):
    path = candidate_scope(record, path, layer)
    if not path.is_file():
        raise ValueError("Candidate source must be a local file.")
    return path


def candidate_evidence_scope(record, data, layer):
    # Explicit proof paths must obey the same ownership rules as the input file.
    rdf, _, _ = engine()
    graph = parse(data)
    ns = rdf.Namespace(NS)
    for path in set(graph.objects(None, ns.path)):
        if str(path):
            candidate_scope(record, str(path), layer)
    embedded_evidence(graph)


def propose(record, path, target, layer, replace=None):
    if target == "expected" and layer != "project":
        raise ValueError("Expected revisions belong to the project layer.")
    path = candidate_source(record, path, layer)
    data = path.read_text(encoding="utf-8")
    candidate_evidence_scope(record, data, layer)
    source_sha = digest(data.encode())
    if replace:
        if target not in {"knowledge", "ontology"}:
            raise ValueError("Replacement ID applies to approved knowledge or ontology layers.")
        manifest = layer_path(record, layer, target) / "approved.json"
        if not manifest.is_file() or replace not in profiles.read(manifest):
            raise ValueError("Replacement must identify an active approved layer revision.")
    evidence = []
    if target == "expected":
        if not all(inventory_roots(record).values()):
            raise ValueError("Registered Spec root is unavailable.")
        extracted, evidence = extract(spec_sources(record), "expected")
        data += "\n" + extracted
    key = store(record, "candidate", data, evidence,
                dict(target=target, layer=layer, source=str(path), sha256=source_sha, replace=replace))
    if target in {"knowledge", "ontology"}:
        with profiles.lock():
            path = profiles.checked(layer_path(record, layer, "candidates") / (key + ".ttl"))
            if not path.exists():
                write_text(path, data)
    return key


ANALYSIS_ROLES = {"preflight", "architect", "bug-analysis", "specification", "policy"}
ANALYSIS_PROMPT = (
    "graph_context.discovery의 등록 Spec 파일 및 Git HEAD 경로를 직접 읽고 영향 관계와 누락 후보를 확인한다. "
    "자동 추출은 의미 분석이 아니다. 실제 원문으로 확인한 관계가 있으면 결과 JSON의 graph_candidate에 "
    "turtle(관계 및 개념 Turtle 문자열), evidence(배열)를 반환한다. 각 evidence에는 node(개념 URI), "
    "source_id, path(등록 원본의 절대 경로), locator(L1 또는 L1-L3), sha256(원문 SHA256), "
    "revision(인벤토리의 Spec revision 또는 Git HEAD), label(해당 행에 존재하는 정확한 원문 인용)을 넣는다. "
    "전체 파일 목록과 지문은 graph result의 고정 result_id로 확인하고 코드는 checkout_path의 실제 작업 트리도 확인한다. "
    "관계의 주어와 새로 선언한 개념마다 근거를 연결한다. 코드는 등록 저장소의 커밋에 있는 실제 원문을 사용한다. "
    "조정자가 근거를 대조하여 프로젝트 knowledge 후보로 저장한다. 의미가 불확실하면 summary에 조사 필요로 남긴다. "
    "scope_recommendation에는 layer(core, personal, profile, project), reason, policy_specific(boolean)를 담는다. "
    "동일한 코어 규칙을 반복하지 않고 기존 ID를 근거로 활용한다. 회사의 가격·수수료·정책 선택은 회사/프로젝트 영역의 적용 조건으로 둔다. "
    "회사 자료에서 발견한 범용 후보도 현재 회사 프로필에 보관하고 일반화·외부 근거 확인 및 별도 승인을 거치기 전 다른 계층에 복제하지 않는다. "
    "승인된 그래프나 온톨로지를 직접 수정하지 않는다."
)


def semantic_candidate(record, payload, run=None, role=None):
    if not isinstance(payload, dict) or not isinstance(payload.get("turtle"), str) or not isinstance(payload.get("evidence"), list):
        raise ValueError("graph_candidate requires turtle and evidence.")
    rdf, _, _ = engine()
    ns = rdf.Namespace(NS)
    candidate_evidence_scope(record, payload["turtle"], "project")
    graph = parse(payload["turtle"])
    evidence = []
    required = {"node", "source_id", "path", "locator", "sha256", "revision", "label"}
    spec_state = inventory(record)["spec_files"]
    for raw in payload["evidence"]:
        if not isinstance(raw, dict) or set(raw) != required or not all(isinstance(v, str) and v for v in raw.values()):
            raise ValueError("Invalid semantic evidence fields.")
        item = dict(raw, method="ai-analysis")
        spec = spec_state.get(item["path"])
        if item["source_id"] in record["specs"] and (not spec or
                (spec["source_id"], spec["revision"]) != (item["source_id"], item["revision"])):
            raise ValueError("Semantic Spec evidence must reference a current registered source revision.")
        verified = verify_evidence(record, item)
        if verified["verification"] != "verified":
            raise ValueError("Semantic evidence " + verified["verification"] + ": " + item["path"])
        node = rdf.URIRef(item["node"])
        if not any(graph.triples((node, None, None))):
            raise ValueError("Evidence node must be a subject of the proposed Turtle.")
        proof = rdf.URIRef(NS + "semantic-evidence:" + digest(canonical(item).encode()))
        graph.add((node, ns.hasEvidence, proof))
        graph.add((proof, rdf.RDF.type, ns.Evidence))
        for name, value in item.items():
            if name != "node":
                graph.add((proof, ns[name], rdf.Literal(value)))
        evidence.append(dict(item, evidence_node=str(proof)))
    subjects = {s for s, _, _ in parse(payload["turtle"])}
    if not subjects or subjects - {rdf.URIRef(item["node"]) for item in evidence}:
        raise ValueError("Every semantic subject requires verified source evidence.")
    recommended = payload.get("scope_recommendation") or {"layer": "project", "reason": "Registered project source evidence", "policy_specific": False}
    if (not isinstance(recommended, dict) or recommended.get("layer") not in {"core", "personal", "profile", "project"}
            or not isinstance(recommended.get("reason"), str) or not recommended["reason"].strip()
            or type(recommended.get("policy_specific")) is not bool):
        raise ValueError("Scope recommendation must identify layer, reason and policy_specific.")
    recommended = dict(recommended)
    if recommended["policy_specific"] and recommended["layer"] in {"core", "personal"}:
        recommended.update(layer="project", reason="Company policy choice: " + recommended["reason"])
    data = serialized(graph)
    candidate_evidence_scope(record, data, "project")
    key = store(record, "candidate", data, evidence,
                dict(target="knowledge", layer="project", analysis_run=run, analysis_role=role,
                     scope_recommendation=recommended))
    with profiles.lock():
        path = profiles.checked(layer_path(record, "project", "candidates") / (key + ".ttl"))
        if not path.exists():
            write_text(path, data)
    return key


def embedded_evidence(graph):
    rdf, _, _ = engine()
    ns = rdf.Namespace(NS)
    links = list(graph.subject_objects(ns.hasEvidence))
    proofs = {proof for _, proof in links} | set(graph.subjects(rdf.RDF.type, ns.Evidence)) | set(graph.subjects(ns.path, None))
    fields = {}
    for proof in proofs:
        item = {}
        for key in ("source_id", "path", "locator", "sha256", "revision", "method", "label"):
            values = set(graph.objects(proof, ns[key]))
            if len(values) > 1:
                raise ValueError("Evidence must declare at most one value for " + key)
            item[key] = str(next(iter(values))) if values else ""
        fields[proof] = item
    return [dict(fields[proof], node=str(node), evidence_node=str(proof)) for node, proof in links]


def record_analysis(result, run, role):
    record = profiles.current()
    if not record or role not in ANALYSIS_ROLES or "graph_candidate" not in result:
        return None
    try:
        key = semantic_candidate(record, result["graph_candidate"], run, role)
        return dict(status="candidate", revision=key)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
        return dict(status="rejected", reason=str(exc))


def layer_path(record, layer, target):
    if layer == "personal":
        root = profiles.home() / "personal"
    elif layer == "profile":
        root = profiles.profile_path(record["profile_id"])
    elif layer == "project":
        root = profiles.project_path(record["profile_id"], record["project_id"])
    else:
        raise ValueError("Unknown layer")
    return profiles.checked(root / target)


def approve(record, key, note=""):
    with closing(database(record)) as db:
        item = revision(db, key)
        if item["kind"] != "candidate":
            raise ValueError("Only a candidate can be approved.")
        meta = item["metadata"]
        target = meta.get("target")
        if target in {"expected", "knowledge", "ontology"}:
            candidate_evidence_scope(record, item["turtle"], "project" if target == "expected" else meta["layer"])
        if meta.get("source"):
            layer = "project" if target == "expected" else meta["layer"]
            source = candidate_source(record, meta["source"], layer)
            data = source.read_text(encoding="utf-8")
            if digest(data.encode()) != meta["sha256"]:
                raise ValueError("Proposed Turtle source changed since candidate creation.")
            candidate_evidence_scope(record, data, layer)
        if target == "expected":
            if not all(inventory_roots(record).values()):
                raise ValueError("Registered Spec root is unavailable.")
            _, evidence = extract(spec_sources(record), "expected")
            if evidence != item["evidence"]:
                raise ValueError("Spec has changed since candidate creation.")
            result = store(record, "expected", item["turtle"], evidence, {"approved_candidate": key}, activate="expected", approval=key)
        elif target in {"knowledge", "ontology"}:
            comparison = compare_candidate(record, item)
            if comparison["core_rule_conflict"]:
                raise ValueError("Core invariant rule conflicts must be resolved in the core repository or a distinct conditional company rule.")
            if any(verify_evidence(record, evidence)["verification"] != "verified" for evidence in item["evidence"]):
                raise ValueError("Candidate source evidence changed or is unavailable.")
            if db.execute("SELECT 1 FROM approvals WHERE id=?", (key,)).fetchone():
                return key
            if comparison["all_duplicate"] and not meta.get("replace"):
                with db:
                    db.execute("INSERT OR IGNORE INTO approvals(id) VALUES (?)", (key,))
                    db.execute("INSERT OR IGNORE INTO approval_details VALUES (?,?,?)", (key, getpass.getuser(), note or "Reuse existing approved rule"))
                return key
            with profiles.lock():
                folder = layer_path(record, meta["layer"], target)
                path = profiles.checked(folder / (key + ".ttl"))
                if not path.exists():
                    write_text(path, item["turtle"])
                if path.read_text(encoding="utf-8") != item["turtle"]:
                    raise ValueError("Approved layer object has changed.")
                manifest = profiles.checked(folder / "approved.json")
                approved = profiles.read(manifest) if manifest.is_file() else {}
                fingerprint = digest(item["turtle"].encode())
                if key in approved and approved[key] != fingerprint:
                    raise ValueError("Approved layer manifest conflicts with candidate.")
                replace = meta.get("replace")
                if replace:
                    if replace not in approved and key not in approved:
                        raise ValueError("The layer revision to replace is no longer active.")
                    approved.pop(replace, None)
                approved[key] = fingerprint
                profiles.write(manifest, approved)
            result = key
        else:
            raise ValueError("This candidate is not approvable.")
        with db:
            db.execute("INSERT OR IGNORE INTO approvals(id) VALUES (?)", (key,))
            db.execute("INSERT OR IGNORE INTO approval_details VALUES (?,?,?)", (key, getpass.getuser(), note))
    return result


def dataset(record, candidate=None):
    rdf, owlrl, _ = engine()
    ds = rdf.Dataset(default_union=True)
    shapes = parse((ONTOLOGY / "shapes.ttl").read_text())
    pins = {}
    evidence = []
    core = (ONTOLOGY / "core.ttl").read_text()
    ds.graph(rdf.URIRef(NS + "core")).__iadd__(parse(core))
    pins["core"] = digest(core.encode())
    pins["shapes"] = digest((ONTOLOGY / "shapes.ttl").read_bytes())
    domains = ONTOLOGY / "domains"
    for path in sorted(domains.glob("*.ttl")):
        data = path.read_text(encoding="utf-8")
        pins["core:" + path.stem] = digest(data.encode())
        if path.name.endswith("shapes.ttl"):
            shapes += parse(data)
        else:
            ds.graph(rdf.URIRef(NS + "core:" + path.stem)).__iadd__(parse(data))
    pending = None
    if candidate:
        with closing(database(record)) as db:
            pending = revision(db, candidate)
    replacement = pending["metadata"] if pending else {}
    for layer in ("personal", "profile", "project"):
        for target in ("knowledge", "ontology"):
            folder = layer_path(record, layer, target)
            manifest = profiles.checked(folder / "approved.json")
            approved = profiles.read(manifest) if manifest.is_file() else {}
            for key, fingerprint in sorted(approved.items()):
                if (replacement.get("layer"), replacement.get("target"), replacement.get("replace")) == (layer, target, key):
                    continue
                if not re.fullmatch("[0-9a-f]{64}", key):
                    raise ValueError("Invalid approved layer ID.")
                path = profiles.checked(folder / (key + ".ttl"))
                data = path.read_text(encoding="utf-8")
                if digest(data.encode()) != fingerprint:
                    raise ValueError("Approved layer content changed.")
                name = f"{layer}:{target}:{key}"
                graph = parse(data)
                ds.graph(rdf.URIRef(NS + name)).__iadd__(graph)
                if target == "ontology":
                    shapes += graph
                pins[name] = digest(data.encode())
    commits = {}
    with closing(database(record)) as db:
        heads = dict(db.execute("SELECT slot,id FROM heads"))
        if candidate:
            pending = revision(db, candidate)
            if pending["metadata"].get("target") in {"pr", "discovery-code"}:
                heads.pop("observed:" + pending["metadata"]["repo_id"], None)
            elif pending["metadata"].get("target") == "expected":
                heads.pop("expected", None)
            heads["candidate"] = candidate
        for slot, key in sorted(heads.items()):
            item = revision(db, key)
            if slot == "candidate" and item["kind"] != "candidate":
                raise ValueError("Explicit candidate must be a candidate revision.")
            metadata = item["metadata"]
            if slot.startswith("observed:") or (slot == "candidate" and metadata.get("target") in {"pr", "discovery-code"}):
                commits[metadata["repo_id"]] = metadata.get("head") or metadata["commit"]
            parsed = parse(item["turtle"])
            ds.graph(rdf.URIRef(NS + slot)).__iadd__(parsed)
            if slot == "candidate" and item["metadata"].get("target") == "ontology":
                shapes += parsed
            evidence.extend(item["evidence"])
            pins[slot] = key
    ns = rdf.Namespace(NS)
    # Keep immutable revisions intact. Only currently supported assertions participate in inference.
    verified = {}
    sources = {}
    # Resolve evidence across named graphs, including proof links to a different layer.
    evidence.extend(embedded_evidence(ds))
    node_terms = {str(node): node for node, _ in ds.subject_objects(ns.hasEvidence)}
    proof_terms = {str(proof): proof for _, proof in ds.subject_objects(ns.hasEvidence)}
    for item in evidence:
        proof = item.get("evidence_node", item["node"] + ":evidence")
        key = (item["node"], proof)
        if key not in verified:
            verified[key] = verify_evidence(record, item, commits, sources)
    evidence = [verified[key] for key in sorted(verified)]
    stale_nodes = set()
    stale_proofs = set()
    for item in evidence:
        if item["verification"] != "verified":
            node = item["node"]
            proof = item.get("evidence_node", node + ":evidence")
            stale_nodes.add(node_terms.get(node, rdf.URIRef(node)))
            stale_proofs.add(proof_terms.get(proof, rdf.URIRef(proof)))
    coverage = {ns.implementedBy: (False, ns.Implementation), ns.implements: (True, ns.Implementation),
                ns.testedBy: (False, ns.Test), ns.tests: (True, ns.Test)}
    for named in ds.graphs():
        for proof in stale_proofs:
            named.remove((None, ns.hasEvidence, proof))
            named.remove((proof, None, None))

    def unsupported_coverage(subject, obj):
        return any(node in stale_nodes or (str(node).startswith(NS + "fragment:") and
                   not list(ds.objects(node, ns.hasEvidence))) for node in (subject, obj))

    for named in ds.graphs():
        for predicate in coverage:
            for subject, obj in list(named.subject_objects(predicate)):
                if unsupported_coverage(subject, obj):
                    named.remove((subject, predicate, obj))
    combined = rdf.Graph()
    for triple in ds.triples((None, None, None)):
        combined.add(triple)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(combined)
    code_evidence = set()
    for item in evidence:
        if item["verification"] != "verified" or item["source_id"] not in commits or is_spec_evidence(record, item):
            continue
        node = node_terms.get(item["node"])
        proof = proof_terms.get(item.get("evidence_node", item["node"] + ":evidence"))
        if node is not None and proof is not None and (node, ns.hasEvidence, proof) in ds:
            code_evidence.add(node)
    unsupported = set()
    for predicate, (inverse, required_type) in coverage.items():
        for subject, obj in list(combined.subject_objects(predicate)):
            feature, implementation = (obj, subject) if inverse else (subject, obj)
            if unsupported_coverage(subject, obj):
                reason = "Source evidence changed or is unavailable."
            elif (implementation, rdf.RDF.type, required_type) not in combined:
                reason = "Coverage target must have type " + str(required_type)
            elif implementation not in code_evidence:
                reason = "Coverage target needs verified code evidence at the evaluated commit."
            else:
                continue
            unsupported.add((str(feature), str(required_type), str(implementation), reason))
            combined.remove((subject, predicate, obj))
            for named in ds.graphs():
                named.remove((subject, predicate, obj))
    inferred = ds.graph(rdf.URIRef(NS + "inferred"))
    for triple in combined:
        if triple not in ds:
            inferred.add(triple)
    coverage_candidates = [dict(feature=feature, required_type=kind, target=target, reason=reason)
                           for feature, kind, target, reason in sorted(unsupported)]
    return ds, combined, shapes, pins, evidence, coverage_candidates


def safe_query(ds, query):
    # Conservative lexical rejection also covers prefixed/commented remote queries.
    from rdflib.plugins.sparql import prepareQuery
    from rdflib.plugins.sparql.parserutils import CompValue
    try:
        prepared = prepareQuery(query)
    except Exception as exc:
        raise ValueError("Invalid read-only SPARQL query.") from exc

    def inspect(value):
        if isinstance(value, CompValue):
            if value.name in {"ServiceGraphPattern", "DatasetClause"} or ("datasetClause" in value and value["datasetClause"]):
                raise ValueError("Remote dataset and SERVICE are disabled.")
            for child in value.values():
                inspect(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                inspect(child)

    inspect(prepared.algebra)
    result = ds.query(prepared)
    if result.type in {"SELECT", "ASK"}:
        return json.loads(result.serialize(format="json"))
    return {"type": result.type, "turtle": result.graph.serialize(format="turtle")}


def search(graph, task, relation_graph=None, ontology=None, seed_nodes=()):
    rdf, _, _ = engine()
    ns = rdf.Namespace(NS)
    relation_graph = relation_graph if relation_graph is not None else graph
    ontology = ontology if ontology is not None else graph
    predicates = set(ontology.subjects(rdf.RDF.type, rdf.OWL.ObjectProperty))
    predicates.update(ontology.subjects(rdf.RDF.type, rdf.OWL.TransitiveProperty))
    predicates.discard(ns.hasEvidence)
    words = set(re.findall(r"\w+", task.casefold()))
    labels = {}
    for node, label in graph.subject_objects(rdf.RDFS.label):
        if (node, rdf.RDF.type, ns.DomainCheck) not in graph:
            labels.setdefault(node, set()).add(str(label))
    seeds = sorted((node for node, values in labels.items() if any(
        words.intersection(re.findall(r"\w+", label.casefold())) or
        (label and label.casefold() in task.casefold()) for label in values)), key=str)
    seeds = list(dict.fromkeys([rdf.URIRef(node) for node in seed_nodes] + seeds))
    queue = deque((node, []) for node in seeds[:100])
    visited = set(seeds[:100])
    matches = []
    symbols = {str(value).casefold() for code in graph.subjects(rdf.RDF.type, ns.CodeFragment)
               for value in graph.objects(code, rdf.RDFS.label)}
    while queue:
        node, path = queue.popleft()
        label = sorted(labels.get(node, {str(node)}))[0]
        relations = []
        for predicate in sorted(predicates, key=str):
            edges = [(node, other, "forward", other) for other in relation_graph.objects(node, predicate)]
            edges += [(other, node, "reverse", other) for other in relation_graph.subjects(predicate, node)]
            for subject, obj, direction, other in sorted(edges, key=lambda edge: tuple(map(str, edge))):
                if not isinstance(other, rdf.URIRef) or other == node:
                    continue
                edge = dict(subject=str(subject), predicate=str(predicate), object=str(obj), direction=direction)
                relations.append(edge)
                if len(path) < 3 and len(visited) < 100 and other not in visited:
                    visited.add(other)
                    queue.append((other, path + [edge]))
        missing = [str(p) for p in (ns.implementedBy, ns.testedBy, ns.hasEvidence)
                   if (node, rdf.RDF.type, ns.Feature) in graph and not list(graph.objects(node, p))]
        if (node, rdf.RDF.type, ns.SpecFragment) in graph and label.casefold() not in symbols:
            missing.append("No matching observed symbol; investigate implementation and tests")
        proofs = sorted(str(proof) for proof in graph.objects(node, ns.hasEvidence))
        matches.append(dict(node=str(node), label=label, relations=relations, path=path,
                            evidence_nodes=proofs, missing_candidates=missing))
    return matches


def evaluate(record, operation, text="", candidate=None):
    rdf, owlrl, shacl = engine()
    current_sources = inventory(record)
    ds, combined, shapes, pins, evidence, coverage_candidates = dataset(record, candidate)
    versions = dict(rdflib=rdf.__version__, owlrl=owlrl.__version__, pyshacl=shacl.__version__,
                    blue_harness=digest(Path(__file__).read_bytes()))
    source_state = {path: item["sha256"] for path, item in current_sources["spec_files"].items()}
    request_key = digest(canonical(dict(operation=operation, text=text, revisions=pins,
                                        source_state=current_sources, evidence=evidence, engine=versions)).encode())
    cache = profiles.runtime_path(record, "cache")
    pointer = profiles.checked(cache / ("request-" + request_key + ".json"))
    if pointer.is_file():
        cached = profiles.read(pointer)
        return load_result(record, cached["result_id"])
    result = dict(profile_id=record["profile_id"], project_id=record["project_id"], operation=operation,
                  input=text, revisions=pins, evidence=evidence, inference="OWL-RL", source_state=source_state,
                  engine=versions, source_inventory=current_sources)
    if operation == "query":
        result["answer"] = safe_query(ds, text)
    elif operation == "search":
        asserted = rdf.Graph()
        approved_ontology = rdf.Graph()
        for named in ds.graphs():
            name = str(named.identifier)
            if name != NS + "inferred":
                asserted += named
            if name == NS + "core" or ":ontology:" in name:
                approved_ontology += named
        seed_nodes = []
        if candidate:
            with closing(database(record)) as db:
                meta = revision(db, candidate)["metadata"]
            if meta.get("target") == "pr":
                repo = record["repositories"][meta["repo_id"]]
                changed_paths = {str(Path(repo["path"]) / path) for path in meta.get("paths", [])}
                seed_nodes = sorted({item["node"] for item in evidence
                                     if item.get("source_id") == meta["repo_id"] and item.get("path") in changed_paths})
        result["matches"] = search(combined, text, asserted, approved_ontology, seed_nodes)
        result["domain_checks"] = domain_knowledge.select(combined, text, result["matches"])
    if operation in {"search", "validate"}:
        try:
            conforms, report, message = shacl.validate(combined, shacl_graph=shapes, inference="none",
                                                      do_owl_imports=False, advanced=False, js=False)
        except Exception as exc:
            raise ValueError(f"SHACL validation failed: {exc}") from exc
        result.update(conforms=bool(conforms), shacl_conforms=bool(conforms), validation=str(message))
    limitations = ["Automatic fragments do not establish semantic implementation or test coverage."]
    incomplete = "expected" not in pins
    if incomplete:
        limitations.append("No approved expected revision.")
    candidate_repo = None
    evaluated_commits = {}
    with closing(database(record)) as db:
        for slot, key in pins.items():
            if slot.startswith("observed:"):
                meta = revision(db, key)["metadata"]
                evaluated_commits[meta["repo_id"]] = meta["commit"]
        if candidate:
            meta = revision(db, candidate)["metadata"]
            if meta.get("target") in {"pr", "discovery-code"}:
                candidate_repo = meta["repo_id"]
                evaluated_commits[candidate_repo] = meta.get("head") or meta["commit"]
    result["evaluated_code_commits"] = evaluated_commits
    for repo_id in record["repositories"]:
        if repo_id != candidate_repo and "observed:" + repo_id not in pins:
            incomplete = True
            limitations.append("No observed revision for " + repo_id)
    expected = {}
    if "expected" in pins:
        with closing(database(record)) as db:
            expected = {item["path"]: item["sha256"] for item in revision(db, pins["expected"])["evidence"]}
    changes = dict(added=sorted(source_state.keys() - expected.keys()),
                   deleted=sorted(expected.keys() - source_state.keys()),
                   changed=sorted(path for path in source_state.keys() & expected.keys()
                                  if source_state[path] != expected[path]))
    result["spec_changes"] = changes
    if not source_state:
        incomplete = True
        limitations.append("No readable registered Spec files.")
    stale = [item for item in evidence if item["verification"] != "verified"]
    if stale:
        incomplete = True
        limitations.append("Source evidence changed or is unavailable at the evaluated revision.")
        result["revalidation_candidates"] = stale
        if operation in {"validate", "search"}:
            result["conforms"] = False
    if coverage_candidates:
        incomplete = True
        result["coverage_candidates"] = coverage_candidates
        limitations.append("Implementation or test coverage requires verified code evidence and the declared target type.")
        if operation in {"validate", "search"}:
            result["conforms"] = False
    for kind, paths in changes.items():
        if paths:
            incomplete = True
            limitations.append("Spec " + kind + ": " + ", ".join(paths))
    for key, root in current_sources["spec_roots"].items():
        if not root["available"]:
            incomplete = True
            limitations.append("Unavailable Spec root: " + key)
    for key, repo in current_sources["repositories"].items():
        if repo.get("working_changes"):
            limitations.append("Uncommitted changes require direct worktree inspection: " + key)
        if "observed:" + key in pins and evaluated_commits[key] != repo.get("integrated"):
            incomplete = True
            limitations.append("Observed revision differs from integration ref: " + key)
    limitations.append("Relation search follows approved object properties in both directions, up to 3 edges and 100 nodes.")
    errors = sorted(str(obj) for obj in combined.objects(None, rdf.URIRef(
        "http://www.daml.org/2002/03/agents/agent-ont#ErrorMessage")))
    if errors:
        result["ontology_conflicts"] = errors
        if operation in {"search", "validate"}:
            result["conforms"] = False
    result["status"] = "incomplete" if incomplete else "ok"
    result["limitations"] = limitations
    key = digest(canonical(result).encode())
    result["result_id"] = key
    profiles.write(cache / (key + ".json"), result)
    profiles.write(pointer, {"result_id": key})
    return result


def load_result(record, key):
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Invalid result ID.")
    result = profiles.read(profiles.runtime_path(record, "cache") / (key + ".json"))
    actual = dict(result)
    stored = actual.pop("result_id", None)
    if (stored != key or digest(canonical(actual).encode()) != key or
            (result.get("profile_id"), result.get("project_id")) != (record["profile_id"], record["project_id"])):
        raise ValueError("Graph result content or scope does not match its ID.")
    return result


def compact(result):
    if not result:
        return result
    selected = dict(result)
    matches = result.get("matches", [])
    selected["matches"] = matches[:30]
    selected["domain_checks"] = result.get("domain_checks", [])[:30]
    if "source_state" in selected:
        selected["source_state"] = dict(list(selected["source_state"].items())[:40])
    for field in ("discovery", "source_inventory"):
        if field in selected:
            manifest = selected[field]
            selected[field] = dict(manifest, spec_files=dict(list(manifest["spec_files"].items())[:40]),
                                   repositories={key: dict(repo, paths=repo.get("paths", [])[:40],
                                                          working_changes=repo.get("working_changes", [])[:40])
                                                 for key, repo in manifest["repositories"].items()})
            selected[field]["full_inventory"] = "graph result " + result["result_id"]
    nodes = {item["node"] for item in selected["matches"]}
    proofs = {proof for item in selected["matches"] for proof in item.get("evidence_nodes", [])}
    relevant = [item for item in result.get("evidence", []) if item.get("node") in nodes or
                item.get("evidence_node", item.get("node", "") + ":evidence") in proofs]
    selected["evidence"] = relevant[:40]
    if "revalidation_candidates" in selected:
        selected["revalidation_candidates"] = selected["revalidation_candidates"][:40]
    if "coverage_candidates" in selected:
        selected["coverage_candidates"] = selected["coverage_candidates"][:40]
    if len(matches) > 30 or len(result.get("domain_checks", [])) > 30 or len(result.get("evidence", [])) > len(selected["evidence"]):
        selected["lookup"] = {"command": "graph result", "result_id": result.get("result_id"),
                              "note": "Full result and source evidence are stored in the scoped cache."}
    return selected


def refresh_integration_ref(repo):
    check_repository(repo)
    ref = repo["integration_ref"]
    if not ref.startswith("refs/remotes/"):
        return
    remote, separator, branch = ref[len("refs/remotes/"):].partition("/")
    if not separator or not re.fullmatch(r"[A-Za-z0-9._-]+", remote) or not branch:
        raise ValueError("Invalid remote integration ref: " + ref)
    profiles.git(repo["path"], "check-ref-format", "refs/heads/" + branch)
    process = subprocess.run(["git", "-C", repo["path"], "fetch", "--no-tags", "--no-write-fetch-head", remote,
                              "+refs/heads/" + branch + ":" + ref], capture_output=True, text=True, timeout=60)
    if process.returncode:
        raise ValueError("Remote integration ref could not be refreshed: " + ref)


def sync(record, validate=True):
    engine()
    outcome = {"observed": {}, "spec_candidate": None, "issues": [], "review_ranges": []}
    failed = set()
    for key, repo in record["repositories"].items():
        try:
            refresh_integration_ref(repo)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failed.add(key)
            outcome["issues"].append(f"{key}: {exc}")
    current = inventory(record)
    with closing(database(record)) as db:
        heads = dict(db.execute("SELECT slot,id FROM heads"))
        expected = ({item["path"]: item["sha256"] for item in revision(db, heads["expected"])["evidence"]}
                    if "expected" in heads else {})
        old_commits = {slot[9:]: revision(db, value)["metadata"]["commit"]
                       for slot, value in heads.items() if slot.startswith("observed:")}
    current_specs = {path: item["sha256"] for path, item in current["spec_files"].items()}
    if "expected" not in heads or current_specs != expected:
        try:
            outcome["spec_candidate"] = scan(record)
        except (ValueError, OSError) as exc:
            outcome["issues"].append(str(exc))
    for repo_id, info in current["repositories"].items():
        if repo_id in failed:
            continue
        commit = info.get("integrated")
        if not commit:
            failed.add(repo_id)
            outcome["issues"].append(f"{repo_id}: integration ref unavailable")
            continue
        if old_commits.get(repo_id) == commit:
            outcome["observed"][repo_id] = {"revision": heads["observed:" + repo_id], "commit": commit, "updated": False}
            continue
        try:
            observed = observe(record, repo_id, commit)
        except (ValueError, OSError) as exc:
            failed.add(repo_id)
            outcome["issues"].append(f"{repo_id}: {exc}")
            continue
        outcome["observed"][repo_id] = {"revision": observed, "commit": commit, "updated": True}
    with closing(database(record)) as db:
        outcome["review_ranges"] = [dict(repository=repo, ref=ref, base=older, head=head,
                                          path=record["repositories"][repo]["path"])
                                    for repo, ref, older, head in db.execute("SELECT repository,ref,base,head FROM integration_pending")
                                    if repo not in failed]
    outcome["approval_required"] = bool(outcome["spec_candidate"])
    return sync_receipt(record, outcome, evaluate(record, "validate")) if validate else outcome


def sync_receipt(record, outcome, checked):
    outcome = dict(outcome, validation={key: checked.get(key) for key in
                   ("result_id", "status", "conforms", "evaluated_code_commits", "limitations")})
    if outcome["issues"]:
        outcome["validation"]["status"] = "incomplete"
        outcome["validation"]["limitations"] = [*(outcome["validation"].get("limitations") or []), *outcome["issues"]]
    # This receipt records integrated facts and validation without approving expected or domain knowledge.
    key = digest(canonical(outcome).encode())
    outcome["receipt_id"] = key
    profiles.write(profiles.runtime_path(record, "cache") / ("sync-" + key + ".json"), outcome)
    return outcome


def pending(record):
    with closing(database(record)) as db:
        rows = db.execute("SELECT r.id,r.data FROM revisions r LEFT JOIN approvals a ON a.id=r.id WHERE a.id IS NULL ORDER BY r.rowid DESC")
        return [dict(revision=key, **item["metadata"]) for key, raw in rows
                if (item := json.loads(raw))["kind"] == "candidate" and item["metadata"].get("target") in {"expected", "knowledge", "ontology"}]


def compare_candidate(record, item):
    rdf, _, _ = engine()
    ns = rdf.Namespace(NS)
    proposed = parse(item["turtle"])
    layers = []
    for path in [ONTOLOGY / "core.ttl", *(ONTOLOGY / "domains").glob("*-rules.ttl")]:
        layers.append(("core:" + path.stem, parse(path.read_text(encoding="utf-8"))))
    for layer in ("personal", "profile", "project"):
        for target in ("knowledge", "ontology"):
            folder = layer_path(record, layer, target)
            manifest = folder / "approved.json"
            if manifest.is_file():
                for key, fingerprint in profiles.read(manifest).items():
                    if not re.fullmatch("[0-9a-f]{64}", key):
                        raise ValueError("Invalid approved layer ID.")
                    text = profiles.checked(folder / (key + ".ttl")).read_text(encoding="utf-8")
                    if digest(text.encode()) != fingerprint:
                        raise ValueError("Approved layer content changed.")
                    layers.append((layer + ":" + target + ":" + key, parse(text)))
    duplicates, conflicts, related_rules = [], [], []
    already_present = set()
    # Compare rule identity and exact normalized text across differently named RDF subjects.
    for layer, existing in layers:
        for subject in set(proposed.subjects()):
            for predicate in (ns.ruleId, ns.check, rdf.RDFS.label, rdf.OWL.sameAs):
                for value in proposed.objects(subject, predicate):
                    matches = set(existing.subjects(predicate, value))
                    if predicate == rdf.OWL.sameAs and (value, None, None) in existing:
                        matches.add(value)
                    for match in matches - {subject}:
                        related_rules.append({"layer": layer, "subject": str(subject), "existing_subject": str(match),
                                              "basis": str(predicate), "value": str(value)})
                        core = layer.startswith("core:") and str(match).startswith(domain_knowledge.RULE_NS)
                        for field in (ns.check, ns.condition):
                            old, new = set(existing.objects(match, field)), set(proposed.objects(subject, field))
                            if old and new and old.isdisjoint(new) and predicate in (ns.ruleId, rdf.OWL.sameAs):
                                conflicts.append({"layer": layer, "subject": str(subject), "predicate": str(field),
                                                  "approved_values": sorted(map(str, old)), "proposed_value": ", ".join(sorted(map(str, new))),
                                                  "core_rule": core})
    checked_properties = {ns.check, ns.condition, ns.case, ns.ruleId}
    for subject, predicate, obj in proposed:
        for layer, existing in layers:
            if (subject, predicate, obj) in existing:
                already_present.add((subject, predicate, obj))
                duplicates.append({"layer": layer, "subject": str(subject), "predicate": str(predicate), "value": str(obj)})
            elif (predicate in checked_properties or (predicate, rdf.RDF.type, rdf.OWL.FunctionalProperty) in existing):
                values = list(existing.objects(subject, predicate))
                if values:
                    conflicts.append({"layer": layer, "subject": str(subject), "predicate": str(predicate),
                                      "approved_values": sorted(map(str, values)), "proposed_value": str(obj),
                                      "core_rule": layer.startswith("core:") and str(subject).startswith(domain_knowledge.RULE_NS)})
    return {"duplicate_triples": duplicates[:100], "duplicate_count": len(already_present),
            "related_rules": related_rules[:100],
            "conflicts": conflicts[:100], "core_rule_conflict": any(item["core_rule"] for item in conflicts),
            "all_duplicate": bool(proposed) and len(already_present) == len(proposed),
            "scope_recommendation": item["metadata"].get("scope_recommendation") or {
                "layer": item["metadata"].get("layer", "project"), "reason": "Explicit candidate scope."}}


def review_candidate(record, key):
    import reports
    with closing(database(record)) as db:
        item = revision(db, key)
        approval = db.execute("SELECT approved_at,approved_by,note FROM approvals LEFT JOIN approval_details USING(id) WHERE id=?", (key,)).fetchone()
    if item["kind"] != "candidate" or item["metadata"].get("target") not in {"expected", "knowledge", "ontology"}:
        raise ValueError("Choose an approvable knowledge, ontology or expected candidate.")
    checked = evaluate(record, "validate", candidate=key)
    comparison = compare_candidate(record, item)
    payload = {"revision": key, "metadata": item["metadata"], "turtle": item["turtle"], "comparison": comparison,
               "evidence": [verify_evidence(record, value) for value in item["evidence"]],
               "validation": {k: checked.get(k) for k in ("result_id", "status", "conforms", "validation", "limitations")},
               "approval": None if not approval else {"approved_at": approval[0], "approved_by": approval[1], "note": approval[2]}}
    path = profiles.checked(base(record) / "candidate" / (key + ".review.html"))
    html = ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>지식 변경 후보 검토</title><style>body{font:16px/1.6 system-ui;max-width:75rem;margin:2rem auto;padding:1rem}dt,td{overflow-wrap:anywhere}dd,li{white-space:pre-wrap}section{border-top:1px solid #bbb}</style>'
            '<h1>지식 변경 후보 검토</h1><p>승인하려면 이 판의 ID를 지정하세요.</p>' +
            ''.join('<section><h2>' + escape(name) + '</h2>' + reports.render(value) + '</section>' for name, value in payload.items()) + '</html>')
    write_text(path, html)
    return {"revision": key, "report_path": str(path), "validation": payload["validation"],
            "approval": payload["approval"], "comparison": comparison}


def integration_receipt(record, repository, ref, base_commit, head_commit, result_id, review):
    with closing(database(record)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("SELECT base,head FROM integration_pending WHERE repository=? AND ref=?",
                             (repository, ref)).fetchone()
        repo = record["repositories"][repository]
        check_repository(repo)
        previous_verified = verified_commit(db, repository, ref)
        covers_pending = not pending or (pending[1] == head_commit and subprocess.run(
            ["git", "-C", repo["path"], "merge-base", "--is-ancestor", base_commit, pending[0]],
            capture_output=True).returncode == 0)
        comparison_base = integration_base(db, repository, ref, repo, pending[0] if pending else None) or (
            profiles.git(repo["path"], "rev-list", "--max-parents=0", "--reverse", head_commit).splitlines()[0])
        # A successful partial review is still a receipt, but it cannot advance the verified baseline.
        complete_range = covers_pending and subprocess.run(
            ["git", "-C", repo["path"], "merge-base", "--is-ancestor", base_commit, comparison_base],
            capture_output=True).returncode == 0
        if previous_verified and complete_range:
            complete_range = subprocess.run(
                ["git", "-C", repo["path"], "merge-base", "--is-ancestor", previous_verified, head_commit],
                capture_output=True).returncode == 0
        value = dict(repository=repository, ref=ref, base=base_commit, head=head_commit,
                     graph_result_id=result_id, review=review, complete_range=complete_range)
        key = digest(canonical(value).encode())
        db.execute("INSERT OR IGNORE INTO integration_reviews(id,repository,ref,head,status,data) VALUES (?,?,?,?,?,?)",
                   (key, repository, ref, head_commit, review["status"], canonical(value)))
        if pending and complete_range and review["status"] == "ok":
            db.execute("DELETE FROM integration_pending WHERE repository=? AND ref=? AND head=?",
                       (repository, ref, head_commit))
    return key


def verified_commit(db, repository, ref):
    row = db.execute("""SELECT head FROM integration_reviews
                       WHERE repository=? AND ref=? AND status='ok'
                       AND COALESCE(json_extract(data,'$.complete_range'),1)=1
                       ORDER BY rowid DESC LIMIT 1""", (repository, ref)).fetchone()
    return row[0] if row else None


def last_verified_commit(record, repository, ref):
    with closing(database(record)) as db:
        return verified_commit(db, repository, ref)


def integration_base(db, repository, ref, repo, pending_base):
    baseline = verified_commit(db, repository, ref)
    if not baseline:
        # Recover the first failed range even if an older implementation cleared its pending row.
        failed = db.execute("""SELECT json_extract(data,'$.base') FROM integration_reviews
                               WHERE repository=? AND ref=? AND status='rework'
                               AND COALESCE(json_extract(data,'$.complete_range'),1)=1
                               ORDER BY rowid LIMIT 1""", (repository, ref)).fetchone()
        baseline = failed[0] if failed else None
    if not pending_base:
        return baseline
    if baseline and subprocess.run(["git", "-C", repo["path"], "merge-base", "--is-ancestor", baseline, pending_base],
                      capture_output=True).returncode == 0:
        return baseline
    return pending_base


def branch_review_base(record, repository, ref):
    repo = record["repositories"][repository]
    check_repository(repo)
    with closing(database(record)) as db:
        pending = db.execute("SELECT base FROM integration_pending WHERE repository=? AND ref=?",
                             (repository, ref)).fetchone()
        return integration_base(db, repository, ref, repo, pending[0] if pending else None)


def context(task, run=None):
    record = profiles.current()
    if not record:
        return None
    try:
        with closing(database(record)) as db:
            if run:
                row = db.execute("SELECT result FROM pins WHERE run=?", (run,)).fetchone()
                if row:
                    return compact(json.loads(row[0]))
            try:
                update = sync(record, validate=False)
                result = evaluate(record, "search", task)
                result = dict(result, discovery=discovery(record), synchronization=sync_receipt(record, update, result))
                if result["synchronization"]["issues"]:
                    result["status"] = "incomplete"
                    result["limitations"] = [*(result.get("limitations") or []), *result["synchronization"]["issues"]]
                result.pop("result_id", None)
                key = digest(canonical(result).encode())
                result["result_id"] = key
                profiles.write(profiles.runtime_path(record, "cache") / (key + ".json"), result)
            except Exception as exc:
                result = {"status": "unavailable", "reason": str(exc), "input": task,
                          "profile_id": record["profile_id"], "project_id": record["project_id"]}
                try:
                    result["discovery"] = discovery(record)
                except (ValueError, OSError) as discovery_error:
                    result["discovery_error"] = str(discovery_error)
                key = digest(canonical(result).encode())
                result["result_id"] = key
                profiles.write(profiles.runtime_path(record, "cache") / (key + ".json"), result)
            if run:
                with db:
                    db.execute("INSERT OR IGNORE INTO pins VALUES (?,?)", (run, canonical(result)))
                    result = json.loads(db.execute("SELECT result FROM pins WHERE run=?", (run,)).fetchone()[0])
            return compact(result)
    except (ValueError, OSError, sqlite3.Error) as exc:
        return {"status": "unavailable", "reason": str(exc)}


def pr_candidate(record, project, base_commit, head_commit, task=""):
    _, common = profiles.repository(project)
    repo_id, repo = next((key, value) for key, value in record["repositories"].items()
                         if value["common_dir"] == str(common))
    commit_id(repo, base_commit)
    head_commit = commit_id(repo, head_commit)
    changed = git_bytes(repo["path"], "diff", "--name-status", "-z", base_commit, head_commit).decode("utf-8", errors="replace").split("\0")
    paths = git_bytes(repo["path"], "diff", "--name-only", "-z", base_commit, head_commit).decode("utf-8", errors="replace").split("\0")
    _, data, evidence = code_extraction(record, repo_id, repo, head_commit)
    key = store(record, "candidate", data, evidence,
                dict(target="pr", repo_id=repo_id, base=base_commit, head=head_commit, changes=changed, paths=paths[:-1]))
    return evaluate(record, "search", text=task + " " + " ".join(paths), candidate=key)


def arguments(commands):
    graph = commands.add_parser("graph")
    graph.add_argument("--profile", required=True)
    graph.add_argument("--project-id", required=True)
    subs = graph.add_subparsers(dest="operation", required=True)
    for op in ("scan", "discover", "status", "validate", "sync"):
        sub = subs.add_parser(op)
        if op == "validate":
            sub.add_argument("--candidate")
        if op == "discover":
            sub.add_argument("--candidate-file", help="Analysis JSON containing turtle and evidence")
    sub = subs.add_parser("observe")
    sub.add_argument("repo_id")
    sub.add_argument("commit")
    sub = subs.add_parser("propose")
    sub.add_argument("path")
    sub.add_argument("--target", choices=("expected", "knowledge", "ontology"), required=True)
    sub.add_argument("--layer", choices=("personal", "profile", "project"), default="project")
    sub.add_argument("--replace", help="Active approved knowledge or ontology revision to replace")
    approval = subs.add_parser("approve")
    approval.add_argument("revision")
    approval.add_argument("--note", default="")
    subs.add_parser("pending")
    subs.add_parser("review-candidate").add_argument("revision")
    subs.add_parser("result").add_argument("result_id")
    subs.add_parser("evidence").add_argument("revision")
    for op in ("search", "query"):
        sub = subs.add_parser(op)
        sub.add_argument("text")
        sub.add_argument("--candidate")


def command(args):
    record = profiles.get_project(args.profile, args.project_id)
    op = args.operation
    if op == "status":
        with closing(database(record)) as db:
            return dict(heads=dict(db.execute("SELECT slot,id FROM heads")),
                        revisions=[dict(id=key, **json.loads(data)["metadata"])
                                   for key, data in db.execute("SELECT id,data FROM revisions")],
                        approvals=[row[0] for row in db.execute("SELECT id FROM approvals")],
                        integration_reviews=[dict(id=key, **json.loads(data)) for key, data in
                                             db.execute("SELECT id,data FROM integration_reviews ORDER BY rowid DESC")])
    if op == "evidence":
        with closing(database(record)) as db:
            item = revision(db, args.revision)
            return {"revision": args.revision, "evidence": [verify_evidence(record, value) for value in item["evidence"]]}
    if op == "result":
        return load_result(record, args.result_id)
    if op == "discover":
        if args.candidate_file:
            path = candidate_source(record, args.candidate_file, "project")
            return {"revision": semantic_candidate(record, json.loads(path.read_text(encoding="utf-8")))}
        return discovery(record)
    if op == "sync":
        return sync(record)
    if op == "scan":
        return {"revision": scan(record)}
    if op == "observe":
        return {"revision": observe(record, args.repo_id, args.commit)}
    if op == "propose":
        return {"revision": propose(record, args.path, args.target, args.layer, args.replace)}
    if op == "pending":
        return pending(record)
    if op == "review-candidate":
        return review_candidate(record, args.revision)
    if op == "approve":
        return {"revision": approve(record, args.revision, args.note)}
    return evaluate(record, op, getattr(args, "text", ""), args.candidate)
