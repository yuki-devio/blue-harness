"""Carry one source-backed impact analysis through design, implementation and verification."""
import hashlib

ANALYSIS_ROLES = {"preflight", "architect", "specification", "bug-analysis", "policy"}
DESIGN_STEPS = {"design", "implementation-design", "requirements", "acceptance"}
VERIFICATION_ROLES = {"reviewer", "qa", "pr-reviewer"}


class UnresolvedImpact(ValueError):
    def __init__(self, plan):
        self.plan = plan
        super().__init__("미해결 영향의 실제 원문과 검증 조건을 확인하세요: " + ", ".join(unresolved_ids(plan)))


def unresolved_ids(plan):
    return [entry["id"] for entry in (plan or {}).get("entries", []) if entry.get("disposition") == "unresolved"]


def _id(value):
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _checks(value):
    return isinstance(value, list) and bool(value) and all(_text(item) for item in value)


def candidates(graph):
    entries = {}
    for match in graph.get("matches", []):
        node = match["node"]
        entries[node] = dict(id=_id(node), node=node, label=match["label"],
                             path=match.get("path", []), missing=match.get("missing_candidates", []),
                             evidence_nodes=match.get("evidence_nodes", []))
    for rule in graph.get("domain_checks", []):
        node = rule["node"]
        entries[node] = dict(id=_id(node), node=node, label=rule["label"], condition=rule["condition"],
                             example=rule["case"], sources=rule["sources"], rule_id=rule["rule_id"],
                             missing=[], path=[], evidence_nodes=[])
    for item in graph.get("revalidation_candidates", []):
        node = item.get("node") or item.get("path")
        if not node or node not in entries:
            continue  # stale unrelated facts remain in the full graph report
        entries[node].setdefault("revalidate", []).append({k: item[k] for k in
            ("path", "locator", "verification", "reason") if k in item})
    return list(entries.values())


def prepare(graph, previous, role, step):
    if not graph and not previous:
        return None
    source = previous.get("source") if previous else {k: graph[k] for k in
        ("profile_id", "project_id", "result_id", "status", "limitations", "lookup") if k in graph}
    if previous:
        entries = previous["entries"]
        mode = ("design" if role in {"architect", "specification"} and step in DESIGN_STEPS else
                "verify" if role in VERIFICATION_ROLES else "reuse")
    else:
        entries = candidates(graph or {})
        mode = "assess" if role in ANALYSIS_ROLES or role == "pr-reviewer" else "reuse"
    required = [item["id"] for item in entries if item.get("disposition") != "excluded"]
    ranges = (graph or {}).get("synchronization", {}).get("review_ranges", []) if mode == "assess" else []
    return dict(mode=mode, source=source, entries=entries, required=required, role=role, integration_ranges=ranges)


def prompt(contract):
    if not contract:
        return ""
    common = (
        "지식 영향 계약의 그래프 관계는 조사 후보이며 실제 Spec, 코드, 규칙의 원문을 대조한다. "
        "그래프가 불완전하거나 누락되면 실제 소스·정책·이전 결정에서 보완한다. "
        "full graph result는 source.result_id로 조회하며, 조회 범위를 숨기지 않는다. "
        "새로 발견한 영향은 impact_discoveries 배열에 label, evidence(실제 경로·위치 또는 관찰), "
        "checks(구체적인 확인 사례 배열), reason을 반환한다. 팀의 승인 범위를 벗어나는 결정은 decision으로 반환한다. "
    )
    mode = contract["mode"]
    if mode == "assess":
        integration = ("integration_ranges가 있으면 해당 저장소별 base와 head의 전체 diff를 실제 정책 및 코드와 대조하고, "
                       "integration_assessments에 repository, base, head, status(ok,rework,blocked), evidence를 반환한다. "
                       "정책 불일치, 누락된 관계, 회귀 위험이 있으면 evidence에 발견 내용을 기록한다. "
                       "요청 기능에 필요한 경우 구현 전 해결·결정을 요청한다. 검증할 수 없는 커밋을 ok 처리하지 않는다. ") if contract["integration_ranges"] else ""
        return common + integration + ("각 required ID마다 impact_assessment에 id, disposition(affected, excluded, unresolved), "
                         "reason, evidence, checks(affected/unresolved의 실제 확인 사례)를 한 건씩 반환한다. "
                         "unresolved가 남으면 ok 또는 already_implemented로 완료할 수 없다. "
                         "설계 전 선행 계약·소비자·데이터·권한·오류·재시도·경계 상황을 확인하고, "
                         "이 근거로 기존 설계/계획 필요 flags를 결정한다. 실제 영향이 없다는 근거를 남긴다.")
    if mode == "design":
        return common + ("각 required ID마다 impact_verification에 id, outcome(covered, excluded), evidence를 반환한다. "
                         "covered는 설계 계약, 상태 전이, 예외 처리, 데이터 호환성 또는 확인 사례가 해당 영향을 어떻게 다루는지 적는다. "
                         "제안한 구현이 해결하지 못하는 미확정 계약은 결정 또는 차단으로 남긴다.")
    if mode == "verify":
        return common + ("각 required ID마다 impact_verification에 id, outcome(verified, excluded), evidence를 반환한다. "
                         "리뷰는 실제 변경과 계약의 코드 근거를, QA는 실행한 검사와 관찰 결과를 기록한다. "
                         "검증할 수 없는 영향은 ok로 처리하지 않는다. 발견한 결함은 기존 재작업 경로를 사용한다.")
    return common + "확인된 영향과 검증 사례를 작업에 재사용하고 기존에 확인한 원문 전체를 반복 조사하지 않는다."


def _indexed(items, required, field):
    if not isinstance(items, list):
        raise ValueError(f"{field} 배열에 영향 ID별 근거가 필요합니다.")
    values = {}
    for item in items:
        if not isinstance(item, dict) or item.get("id") not in required or item["id"] in values:
            raise ValueError(f"{field}에 유효하고 중복 없는 영향 ID를 사용하세요.")
        values[item["id"]] = item
    if set(values) != set(required):
        raise ValueError(f"{field}에서 누락된 영향 ID: {', '.join(sorted(set(required) - set(values)))}")
    return values


def apply(contract, result):
    if not contract or result.get("status") not in {"ok", "already_implemented", "rework"}:
        return None
    mode = contract["mode"]
    success = (result["status"] in {"ok", "already_implemented"} or
               (contract.get("role") == "pr-reviewer" and mode == "assess" and result["status"] == "rework"))
    entries = [dict(item) for item in contract["entries"]]
    required = contract["required"]
    verified = []
    if success and mode == "assess" and required:
        outcomes = _indexed(result.get("impact_assessment"), required, "impact_assessment")
        for entry in entries:
            item = outcomes[entry["id"]]
            disposition = item.get("disposition")
            if (disposition not in {"affected", "excluded", "unresolved"} or not _text(item.get("reason"))
                    or not _text(item.get("evidence")) or (disposition != "excluded" and not _checks(item.get("checks")))):
                raise ValueError("영향 판단, 원문 근거 및 확인 사례가 필요합니다: " + entry["id"])
            entry.update(disposition=disposition, reason=item["reason"], origin=item["evidence"],
                         checks=item.get("checks", []))
    elif success and mode in {"design", "verify"} and required:
        outcomes = _indexed(result.get("impact_verification"), required, "impact_verification")
        accepted = {"covered", "excluded"} if mode == "design" else {"verified", "excluded"}
        for entry in entries:
            if entry["id"] not in outcomes:
                continue
            item = outcomes[entry["id"]]
            if item.get("outcome") not in accepted or not _text(item.get("evidence")):
                raise ValueError("영향에 대한 검증·설계 근거가 필요합니다: " + entry["id"])
            verified.append({"id": entry["id"], "outcome": item["outcome"], "evidence": item["evidence"]})
            if mode == "design" and item["outcome"] == "excluded":
                entry.update(disposition="excluded", reason=item["evidence"])
    discoveries = result.get("impact_discoveries", [])
    if not isinstance(discoveries, list):
        raise ValueError("impact_discoveries는 배열이어야 합니다.")
    by_id = {entry["id"]: entry for entry in entries}
    for item in discoveries:
        if not isinstance(item, dict) or not all(_text(item.get(k)) for k in ("label", "reason", "evidence")) or not _checks(item.get("checks")):
            raise ValueError("추가 영향에는 이름, 근거, 이유 및 실제 확인 사례가 필요합니다.")
        key = _id(item["label"] + "\n" + item["evidence"])
        if key not in by_id:
            entry = dict(id=key, label=item["label"], disposition="affected", reason=item["reason"],
                         origin=item["evidence"], checks=item["checks"], discovered=True)
            entries.append(entry)
            by_id[key] = entry
        elif by_id[key].get("discovered"):
            entry = by_id[key]
            entry["checks"] = list(dict.fromkeys([*entry.get("checks", []), *item["checks"]]))
    if success and mode == "verify" and discoveries:
        # Review/QA can identify another affected path; it must be tested before a successful completion.
        raise ValueError("새 영향이 발견되었습니다. 재작업 판정으로 해당 사례를 검증하세요.")
    integration_reviews = []
    if success and mode == "assess" and contract["integration_ranges"]:
        expected = {item["repository"]: item for item in contract["integration_ranges"]}
        rows = result.get("integration_assessments")
        if not isinstance(rows, list) or len(rows) != len(expected):
            raise ValueError("통합 브랜치 변경 범위별 integration_assessments가 필요합니다.")
        for item in rows:
            if not isinstance(item, dict) or item.get("repository") not in expected:
                raise ValueError("등록된 통합 변경 범위를 지정하세요.")
            original = expected.pop(item["repository"])
            if ((item.get("base"), item.get("head")) != (original["base"], original["head"])
                    or item.get("status") not in {"ok", "rework", "blocked"} or not _text(item.get("evidence"))):
                raise ValueError("실제로 검토한 통합 커밋 및 판단 근거가 필요합니다.")
            integration_reviews.append(dict(original, status=item["status"], evidence=item["evidence"]))
    plan = dict(source=contract["source"], entries=entries, verified=verified, stage=mode,
                integration_reviews=integration_reviews)
    if result["status"] in {"ok", "already_implemented"} and unresolved_ids(plan):
        raise UnresolvedImpact(plan)
    return plan
