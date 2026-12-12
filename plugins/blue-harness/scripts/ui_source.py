"""Use the current product code as the baseline for UI work across developers."""
import os
import re
import subprocess

import design_audit
import ui_policy

GUIDANCE = ("기존 화면의 기준은 작업 트리의 실제 제품이다. 팀 시안과 구현이 다르면 현재 제품의 "
            "화면·동작을 보존하고 요청한 범위만 바꾼다. 변경 전 제품의 재현 동작을 QA에서 같은 조건으로 "
            "다시 검사한다. 기존 동작을 되돌릴 필요가 있으면 차이와 사유를 제시해 명시적인 결정을 받는다.")


def _remote_git(folder, *args):
    try:
        result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=25,
                                env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except subprocess.TimeoutExpired as exc:
        raise ValueError("팀 코드 기준 브랜치 조회 시간이 초과되었습니다. 연결 확인 후 재개하세요.") from exc
    if result.returncode:
        raise ValueError("팀 코드 기준 브랜치를 확인하지 못했습니다. 원격 접근 권한과 source_branch 설정을 확인한 뒤 재개하세요.")
    return result.stdout.strip()


def _upstream(folder, config, remotes):
    remote = config.get("source_remote")
    if not remote:
        if "origin" in remotes:
            remote = "origin"
        elif len(remotes) == 1:
            remote = remotes[0]
    if not remote or remote not in remotes or remote.startswith("-"):
        raise ValueError("ui_review.source_remote에 팀의 Git 원격 이름을 지정하세요.")
    branch = config.get("source_branch")
    ref = "refs/heads/" + branch if branch else "HEAD"
    advertised = _remote_git(folder, "ls-remote", "--symref", "--", remote, ref).splitlines()
    name, tip = ref, ""
    for line in advertised:
        value, _, key = line.partition("\t")
        if key != ref:
            continue
        if value.startswith("ref: refs/heads/"):
            name = value[5:]
        elif re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
            tip = value
    if not tip:
        raise ValueError("원격 기준 브랜치를 찾을 수 없습니다. ui_review.source_branch를 확인하세요.")
    if not design_audit.git(folder, "rev-parse", "--verify", "-q", tip+"^{commit}", optional=True):
        _remote_git(folder, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--refmap=", "--", remote, name)
        if not design_audit.git(folder, "rev-parse", "--verify", "-q", tip+"^{commit}", optional=True):
            raise ValueError("조회 중 팀 기준 커밋이 변경되었습니다. 다시 실행하세요.")
    return remote + "/" + name.replace("refs/heads/", "", 1), tip


def inspect(root, owner, folder, db, screen_ids=(), files=()):
    config = ui_policy.settings(root, owner)
    head = design_audit.git(folder, "rev-parse", "--verify", "-q", "HEAD^{commit}", optional=True).strip()
    remotes = design_audit.git(folder, "remote", optional=True).splitlines()
    mappings = [m for m in config["mappings"] if not screen_ids or m["screen_id"] in screen_ids]
    ids = {m["screen_id"] for m in mappings}
    patterns = []
    if mappings and (not screen_ids or set(screen_ids) <= ids):
        for m in mappings:
            patterns.extend(design_audit._patterns(m["code"]))
    if files:
        patterns.extend(":(literal)"+p for p in files)
    if not patterns:
        patterns = design_audit._patterns(config["ui_paths"]) if config.get("ui_paths") else ["."]
    result = dict(checkout=head or None, basis="현재 작업 트리", guidance=GUIDANCE, pending_design=[])
    if remotes or config.get("source_branch") or config.get("source_remote"):
        label, tip = _upstream(folder, config, remotes)
        base = design_audit.git(folder, "merge-base", head, tip, optional=True).strip() if head else ""
        if not base:
            raise ValueError(f"{label}와 현재 작업 트리의 공통 기준 커밋을 확인하세요.")
        if tip != base:
            def changed(left, right):
                return set(design_audit.git(folder, "diff", "--relative", "--no-renames", "--name-only", "-z",
                                            left, right, "--", *patterns).split("\0")) - {""}
            missing = changed(base, tip) & changed(head, tip)
            if missing:
                names = ", ".join(sorted(missing)[:8])
                raise ValueError(f"현재 작업 트리에 팀 UI 변경이 반영되지 않았습니다 · {label} {tip[:12]} · {names}. "
                                 "팀 변경을 작업 브랜치에 통합한 뒤 같은 실행을 재개하세요.")
        result.update(basis=label, team_commit=tip)
    if head and mappings:
        for row in design_audit.audit(root, owner, db, latest=True):
            if row["screen_id"] in ids and row["decision"] != "confirmed":
                result["pending_design"].append(dict(screen_id=row["screen_id"], code_commit=row["code_commit"],
                                                     author=row["author"], date=row["date"], design=row["design"], status=row["status"],
                                                     requested=row["screen_id"] in screen_ids))
    return result


def check_board(baseline, manifest):
    """An existing mapped screen with unresolved design drift needs real before evidence."""
    states = manifest["states"]
    shown = {s.get("screen_id") for s in states}
    for row in baseline.get("pending_design", []):
        key = row["screen_id"]
        if key not in shown and not row.get("requested"):
            continue
        if not any(s.get("screen_id") == key and s.get("kind") == "existing" and s.get("before") for s in states):
            raise ValueError(f"{key} 팀 시안의 일치 여부가 미확인입니다. 현재 코드에서 기존 화면을 캡처해 비교하세요.")
