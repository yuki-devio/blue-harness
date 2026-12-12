"""이번 실행의 담당 역할을 이슈 원본·프로젝트 라벨 관례·명시적 요청에서 결정한다."""
import json

import issues
import workspace

ROLES = ("backend", "frontend", "app")
LABELS = {"be": "backend", "backend": "backend", "백엔드": "backend", "fe": "frontend",
          "frontend": "frontend", "프론트엔드": "frontend", "app": "app", "mobile": "app", "앱": "app"}


def issue_scope(owner, url):
    config = workspace.state_dir(owner) / "role-labels.json"
    mapping = dict(LABELS)
    if config.resolve() != config:
        raise ValueError("라벨 설정 경로를 확인하세요.")
    if config.exists():
        for label, role in workspace.read_object(config).items():
            if role is not None and role not in ROLES:
                raise ValueError(f"역할 라벨 {label}의 대상이 올바르지 않습니다.")
            mapping[label.casefold()] = role
    try:
        issue = json.loads(issues.api(owner, issues.linked_issue(url)))
        labels = [dict(name=v["name"], description=v.get("description") or "") for v in issue["labels"]]
    except (OSError, ValueError, KeyError, TypeError):
        return dict(url=url, available=False, roles=[])
    roles = sorted({mapping[l["name"].casefold()] for l in labels if mapping.get(l["name"].casefold())})
    return dict(url=url, available=True, labels=labels, roles=roles,
                assignees=[u["login"] for u in issue.get("assignees", [])])


def resolve(run, result):
    proposed = result.get("implementation_roles", [])
    if not isinstance(proposed, list) or any(r not in ROLES for r in proposed):
        raise ValueError("implementation_roles에는 backend, frontend, app 중 실제 변경 역할을 지정하세요.")
    explicit = run.get("requested_roles", [])
    labeled = run.get("issue_scope", {}).get("roles", [])
    if "all" in explicit and len(set(explicit)) > 1:
        raise ValueError("all 또는 담당 역할 목록 중 하나를 선택하세요.")
    if explicit:
        if "all" in explicit:
            roles = proposed
            if not roles:
                return None, "전체 담당 범위에서 실제로 변경할 영역을 확인하세요."
        else:
            roles = [r for r in explicit if not proposed or r in proposed]
            if not roles:
                return None, "지정한 담당 범위와 분석한 변경 영역이 다릅니다."
    elif len(labeled) == 1:
        if proposed and labeled[0] not in proposed:
            return None, "담당 이슈 라벨과 요청의 변경 영역이 다릅니다."
        roles = labeled
    elif len(labeled) > 1:
        quote = result.get("scope_quote")
        requests = [run.get("task", ""), *(row["summary"] for row in run.get("history", []) if row["status"] == "user")]
        if (not isinstance(quote, str) or not quote.strip() or not any(quote in text for text in requests)
                or not result.get("scope_evidence") or not proposed or set(proposed) - set(labeled)):
            return None, "이슈에 여러 역할 라벨이 있습니다. 이번에 맡을 역할 또는 전체 담당 여부를 알려주세요."
        roles = proposed
    else:
        roles = proposed
        if run.get("issue_scope", {}).get("available") is False and not (roles and result.get("scope_evidence")):
            return None, "GitHub 이슈 원본을 읽을 수 없습니다. 이번 작업의 담당 범위를 알려주세요."
    return list(dict.fromkeys(roles)), ""
