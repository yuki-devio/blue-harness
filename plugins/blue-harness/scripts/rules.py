"""프로젝트 지침과 결과 양식을 역할·스킬·단계별로 적용한다."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

import workspace
import profiles

SCOPES = ("workflows", "roles", "skills", "steps")
RULE_KEYS = {"instructions", "instruction_files", "template", "template_file", "required_fields"}
PLUGIN = Path(__file__).resolve().parents[1]
SKILLS = sorted(p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md"))
ROLES = sorted(p.stem for p in (PLUGIN / "agents").glob("*.md"))


def markdown_definition(path):
    source = path.read_text(encoding="utf-8")
    _, front, body = source.split("---\n", 2)
    description = next(line[len("description: "):] for line in front.splitlines()
                       if line.startswith("description: "))
    return description, body.strip()


def rule_path(project, personal):
    base = workspace.state_dir(project)
    if personal:
        filename = "personal-rules.json"
        if profiles.current():
            # Runtime is shared by the service; rule references are relative to the target project.
            key = hashlib.sha256(os.fsencode(project.resolve())).hexdigest()[:24]
            filename = f"personal-rules-{key}.json"
        path = workspace.runtime_dir(project) / filename
    else:
        path = base / "rules.json"
    if path.resolve() != path:
        raise ValueError(f"지침 경로가 심볼릭 링크입니다: {path}")
    return path


def read(project, personal=False):
    path = rule_path(project, personal)
    config = workspace.read_object(path) if path.exists() or path.is_symlink() else {}
    unknown = config.keys() - {"common", *SCOPES}
    if unknown:
        raise ValueError(f"{path}: 알 수 없는 범위 {sorted(unknown)}")
    for scope in SCOPES:
        if not isinstance(config.get(scope, {}), dict):
            raise ValueError(f"{path}: {scope}에는 이름별 규칙 객체가 필요합니다.")
    return config


def normalize(project, name, rule):
    if not isinstance(rule, dict) or rule.keys() - RULE_KEYS:
        raise ValueError(f"{project}/.blue-harness/rules.json: {name}의 규칙 키를 확인하세요.")
    rule = dict(rule)
    for key in ("instructions", "instruction_files", "required_fields"):
        values = rule.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
            raise ValueError(f"{name}.{key}: 비어 있지 않은 문자열 배열이 필요합니다.")
    if rule.get("instruction_files"):
        rule["references"] = {f: workspace.local_path(project, f).read_text(encoding="utf-8")
                              for f in rule["instruction_files"]}
    if "template_file" in rule:
        if "template" in rule:
            raise ValueError(f"{name}: template과 template_file 중 하나를 지정하세요.")
        rule["template"] = workspace.local_path(project, rule["template_file"]).read_text(encoding="utf-8")
    if "template" in rule and not (isinstance(rule["template"], str) and rule["template"].strip()):
        raise ValueError(f"{name}.template: 비어 있지 않은 문자열이 필요합니다.")
    return rule


def resolve(project, role, skill=None, workflow=None, step=None):
    sections = []
    for personal in (False, True):
        config = read(project, personal)
        prefix = "personal." if personal else ""
        if "common" in config:
            sections.append((prefix + "common", config["common"]))
        for scope, key in zip(SCOPES, (workflow, role, skill, f"{workflow}/{step}")):
            if scope == "roles" and role in ("backend", "frontend", "app") and "developer" in config.get(scope, {}):
                sections.append((prefix + "roles.developer", config[scope]["developer"]))
            if scope == "roles" and role == "pr-reviewer" and "reviewer" in config.get(scope, {}):
                sections.append((prefix + "roles.reviewer", config[scope]["reviewer"]))
            if key in config.get(scope, {}):
                sections.append((f"{prefix}{scope}.{key}", config[scope][key]))
    result = {}
    if role in ("reviewer", "pr-reviewer") and (project / "REVIEW.md").is_file():
        sections.insert(0, ("REVIEW.md", {"instruction_files": ["REVIEW.md"]}))
    for name, raw in sections:
        rule = normalize(project, name, raw)
        for key in ("instructions", "required_fields"):
            if rule.get(key):
                result[key] = list(dict.fromkeys(result.get(key, []) + rule[key]))
        if "references" in rule:
            result.setdefault("references", {}).update(rule["references"])
        if "template" in rule:
            result["template"] = rule["template"]
            result.pop("template_file", None)
            if "template_file" in rule:
                result["template_file"] = rule["template_file"]
        result.setdefault("sources", []).append(name)
    return result


def validate(project, config, workflows, expand_steps):
    selectors = {"roles": ROLES, "skills": SKILLS, "workflows": [*workflows, "auto"],
                 "steps": {f"{name}/{s['id']}" for name in workflows for s in expand_steps(name) if "agent" in s}
                          | {f"{name}/issue-draft" for name in workflows} | {"auto/route"}}
    if "common" in config:
        normalize(project, "common", config["common"])
    for scope in SCOPES:
        for key, raw in config.get(scope, {}).items():
            if key not in selectors[scope]:
                raise ValueError(f"{project}/.blue-harness/rules.json: 알 수 없는 {scope} 이름 {key}")
            normalize(project, f"{scope}.{key}", raw)


def update(project, scope, name, patch, workflows, expand_steps, personal=False):
    if (scope == "common") != (name is None):
        raise ValueError("common 이외의 범위에는 --name으로 적용 대상을 지정하세요.")
    if not isinstance(patch, dict) or patch.keys() - RULE_KEYS:
        raise ValueError("변경할 지침 키와 값을 JSON 객체로 전달하세요.")
    if personal:
        workspace.prepare_local_state(project)
    path = rule_path(project, personal)
    directory = path.parent
    directory.mkdir(exist_ok=True)
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        config = read(project, personal)
        parent = config if scope == "common" else config.setdefault(scope, {})
        key = name or "common"
        current = parent.get(key, {})
        if not isinstance(current, dict):
            raise ValueError(f"{scope}.{key}: 규칙은 객체여야 합니다.")
        parent[key] = {k: v for k, v in {**current, **patch}.items() if v is not None}
        validate(project, config, workflows, expand_steps)
        if not parent[key]:
            del parent[key]
        if scope != "common" and not parent:
            del config[scope]
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump(config, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        os.close(fd)


def prompt(resolved):
    if not resolved:
        return ""
    return ("프로젝트 지침(project_rules)의 instructions와 references의 해당 업무 규칙을 현재 작업에 적용하고 template에 맞춰 산출물을 작성한다. "
            "승인·차단·QA 판정은 기존 단계 계약을 따른다. 성공 결과에 required_fields가 있으면 "
            "각 키에 비어 있지 않은 문자열 근거를 담은 report 객체를 반환한다. 앞 단계의 project_rules와 report를 검토 근거로 사용한다. "
            "incomplete_report 재개 시 이미 반영된 변경과 이전 근거를 확인하고 누락된 항목을 보완한다.")


def check(resolved, result):
    if not isinstance(result, dict):
        raise ValueError("단계 결과는 JSON 객체여야 합니다.")
    if result.get("status") not in {"ok", "already_implemented"}:
        return
    report = result.get("report")
    for key in resolved.get("required_fields", []):
        if not isinstance(report, dict) or not isinstance(report.get(key), str) or not report[key].strip():
            raise ValueError(f"프로젝트 규칙이 요구한 report 필드가 없습니다: {key}")


def arguments(commands):
    parser = commands.add_parser("rules", help="프로젝트 업무 지침 조회·검증")
    actions = parser.add_subparsers(dest="operation", required=True)
    for name in ("show", "validate"):
        sub = actions.add_parser(name)
        sub.add_argument("--project", help="워크스페이스 상대 경로")
        if name == "show":
            sub.add_argument("--role", required=True, choices=ROLES)
            sub.add_argument("--skill", choices=SKILLS)
    sub = actions.add_parser("set", help="지정 범위의 요청한 설정 키만 갱신")
    sub.add_argument("--project", help="워크스페이스 상대 경로")
    sub.add_argument("--personal", action="store_true", help="현재 프로젝트의 Git 제외 개인 설정에 저장")
    sub.add_argument("--scope", choices=("common", *SCOPES), required=True)
    sub.add_argument("--name", help="워크플로우, 역할, 스킬 또는 워크플로우/단계 이름")
    sub.add_argument("--file", default="-", help="변경 JSON 파일, 기본값은 표준 입력")
    sub = actions.add_parser("check", help="Orca brief의 필수 결과 항목 검사")
    sub.add_argument("--brief", required=True)
    sub.add_argument("--result", required=True)
