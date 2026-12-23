"""Select UI review depth and keep the issue's design decisions reproducible."""
from pathlib import Path

import workspace

LEVELS = ("visual", "interaction", "feature", "discovery")
EXISTING_PATTERN_RULE = "existing-ux-pattern"
EXISTING_PATTERN_DESCRIPTION = (
    "기존 화면의 스타일 가이드·디자인 토큰·컴포넌트·UX 패턴으로 변경 범위와 결과가 명확하며 "
    "동작·상태·권한·오류·이동 흐름이 그대로인 표현 변경. 실제 원본과 같은 조건의 구현 전후 검증을 수행한다."
)
GUIDANCE = """화면 변경은 ui_change={level,reason,screens,checks,rule_id,files}로 분류한다.
visual은 동작·상태·권한·오류·이동 흐름이 그대로인 표현 변경이다. 기존 스타일 가이드와 UX 구조의 근거로 결과를 결정할 수 있으면 기본 existing-ux-pattern 규칙(설정에 등록된 경우)을 적용한다. reason에 확인한 가이드의 항목이나 컴포넌트 패턴과 동작이 그대로인 이유를 적고, rule_id에는 실제 preapproved_rules에 등록된 ID를, files에는 실제 변경 전 제품 상대 소스 경로를 넣는다. checks는 같은 조건의 화면·행동 확인 사례로 구성한다. 근거가 불충분하거나 새로운 UX 결정이 필요하면 interaction, feature 또는 discovery로 분류한다. 승인된 표현 변경은 구현 전에 기준을 고정하고 QA가 실제 전후를 비교하며 스토리보드 단계는 생략한다.
interaction은 기존 화면의 행동·상태 변경, feature는 기존 패턴으로 새 화면을 추가하는 경우다.
discovery는 정책·흐름 미정, 여러 팀이 재사용하거나 여러 이슈가 막힌 경우다. 사용자가 할 과업, 대안, 영향받는 팀을 먼저 정리한다.
screens는 영향을 받는 안정적인 화면 ID, checks는 실제로 확인할 행동 배열이다. 디자인 원본의 버전과 재사용할 코드 컴포넌트를 인계한다."""


def settings(root, owner):
    config = dict(surface_mode="affected", preapproved_rules={EXISTING_PATTERN_RULE: EXISTING_PATTERN_DESCRIPTION},
                  mappings=[], team_delivery="local-review")
    for folder in dict.fromkeys((root, owner)):
        path = folder / ".blue-harness.json"
        if path.is_file():
            policy = workspace.read_object(path).get("ui_review", {})
            if not isinstance(policy, dict):
                raise ValueError("ui_review 설정에 객체가 필요합니다.")
            config.update(policy)
    if config["surface_mode"] not in ("affected", "all"):
        raise ValueError("ui_review.surface_mode에는 affected 또는 all을 지정하세요.")
    if not isinstance(config["preapproved_rules"], dict) or not all(
        isinstance(v, str) and v.strip() for v in config["preapproved_rules"].values()
    ):
        raise ValueError("preapproved_rules는 승인 규칙 ID와 허용 범위 설명의 객체입니다.")
    if config["team_delivery"] not in ("local-review", "pull-request"):
        raise ValueError("team_delivery에는 local-review 또는 pull-request를 지정하세요.")
    for key in ("source_remote", "source_branch"):
        if key in config and (not isinstance(config[key], str) or not config[key].strip()
                              or config[key].startswith("-") or any(c.isspace() for c in config[key])):
            raise ValueError(f"ui_review.{key}에 실제 Git 이름을 지정하세요.")
    config.setdefault("design_tool", "figma" if config.get("figma_file") else "html")
    if config["design_tool"] not in ("figma", "pen", "html"):
        raise ValueError("ui_review.design_tool에는 figma, pen 또는 html을 지정하세요.")
    if "figma_file" in config:
        import ui_figma
        config["figma_file"] = ui_figma.file_url(config["figma_file"])
    slots = config.get("figma_runtimes", [])
    if not isinstance(slots, list) or len(slots) > 6 or any(r not in ("claude", "codex") for r in slots):
        raise ValueError("ui_review.figma_runtimes에는 최대 6개의 claude 또는 codex 실행 슬롯을 지정하세요.")
    if type(config.get("pen_parallel", True)) is not bool:
        raise ValueError("ui_review.pen_parallel은 true 또는 false여야 합니다.")
    runtimes = config.get("pen_runtimes", [])
    if not isinstance(runtimes, list) or len(runtimes) > 6 or any(r not in ("claude", "codex") for r in runtimes):
        raise ValueError("ui_review.pen_runtimes에는 최대 6개의 claude 또는 codex 실행 슬롯을 지정하세요.")
    entries = config["mappings"]
    if not isinstance(entries, list):
        raise ValueError("ui_review.mappings에는 화면별 설정 목록이 필요합니다.")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("각 화면 매핑에 screen_id, code, design이 필요합니다.")
        key, paths, design = (entry.get(k) for k in ("screen_id", "code", "design"))
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("각 매핑에 고유한 화면 ID가 필요합니다.")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("각 화면의 code에 프로젝트 상대 경로 또는 glob을 지정하세요.")
        if not isinstance(design, str) or not design.strip() or Path(design).is_absolute() or any(
            part.startswith(".") for part in design.split("/")
        ):
            raise ValueError("design에 워크스페이스 안의 팀 시안 상대 경로를 지정하세요.")
        seen.add(key)
    return config


def classify(raw, config):
    if raw is None:
        return dict(level="interaction", reason="세부 분류 없음 · 영향 흐름 검토", screens=[], checks=[])
    if not isinstance(raw, dict) or raw.get("level") not in LEVELS:
        raise ValueError("UI 변경의 검토 수준을 확인하세요.")
    item = {k: raw.get(k) for k in ("level", "reason", "screens", "checks")}
    if not isinstance(item["reason"], str) or not item["reason"].strip():
        raise ValueError("UI 변경의 판단 근거가 필요합니다.")
    for k in ("screens", "checks"):
        if not isinstance(item[k], list) or not item[k] or not all(isinstance(x, str) and x.strip() for x in item[k]):
            raise ValueError(f"UI 변경 범위에 {k} 배열이 필요합니다.")
    files = raw.get("files", [])
    if not isinstance(files, list) or not all(isinstance(name, str) and name and not Path(name).is_absolute()
                                              and ".." not in Path(name).parts for name in files):
        raise ValueError("UI 영향 파일에는 프로젝트 상대 경로가 필요합니다.")
    if files:
        item["files"] = files
    if item["level"] == "visual":
        rule = raw.get("rule_id")
        if (isinstance(rule, str) and rule in config["preapproved_rules"]
                and (rule != EXISTING_PATTERN_RULE or files)):
            item.update(rule_id=rule, approved_rule=config["preapproved_rules"][rule])
        else:
            item.update(level="interaction", reason=item["reason"]+" · 적용 가능한 사전 승인 규칙 또는 실제 원본 근거가 없어 사람 검토")
    return item
