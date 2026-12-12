"""Orca의 사전 승인 표현 변경을 실제 원본 스냅샷과 이슈별 QA 근거로 연결한다."""
import json
from pathlib import Path
import subprocess

import issues
import ui_policy
import ui_source
import visual_evidence
import workspace


def arguments(actions):
    for name, help_text in (("visual-baseline", "Orca 구현 전 원본 화면 소스 해시 고정"),
                            ("visual-publish", "Orca 최종 제품의 실제 전후 검증 HTML 등록")):
        parser = actions.add_parser(name, help=help_text)
        parser.add_argument("--run-id", required=True, help="Orca Run ID")
        parser.add_argument("--project", help="워크스페이스 상대 소유 프로젝트")
        parser.add_argument("--source", type=Path, help="실제 제품 폴더 또는 같은 프로젝트의 Git 작업 트리")
        parser.add_argument("--issue-url", help="담당 GitHub 이슈 URL")
        if name == "visual-baseline":
            parser.add_argument("--rule-id", required=True, help="프로젝트에 사전 승인된 표현 변경 규칙 ID")
            for key in ("screen", "file", "check"):
                parser.add_argument("--"+key, action="append", required=True)
        else:
            parser.add_argument("--directory", type=Path, help="이 실행의 visual-evidence.json 폴더")


def _project_tree(source, owner):
    if source == owner:
        return
    def identity(folder):
        try:
            top = Path(subprocess.check_output(["git", "-C", str(folder), "rev-parse", "--show-toplevel"],
                                               text=True, stderr=subprocess.DEVNULL).strip()).resolve()
            common = subprocess.check_output(["git", "-C", str(folder), "rev-parse", "--git-common-dir"],
                                             text=True, stderr=subprocess.DEVNULL).strip()
            return (folder / common).resolve(), folder.relative_to(top)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise ValueError("해당 소유 프로젝트 또는 같은 프로젝트의 Git 작업 트리를 지정하세요.") from exc
    if not source.is_dir() or identity(source) != identity(owner):
        raise ValueError("소유 프로젝트의 같은 상대 위치에 있는 Git 작업 트리가 필요합니다.")


def command(args, root, owner, db):
    from workflow import emit, store_run_issue

    run_id = args.run_id if args.run_id.startswith("orca:") else "orca:" + args.run_id
    if not run_id[5:]:
        raise ValueError("Orca Run ID가 필요합니다.")
    project = workspace.local_path(root, args.project, directory=True) if args.project else Path(owner)
    source = (args.source or project).resolve()
    _project_tree(source, project)
    folder = visual_evidence.evidence_dir(root, run_id)
    issue = issues.issue_key(args.issue_url) if args.issue_url else ""
    settings = ui_policy.settings(root, project)
    identity = dict(project=project.relative_to(root).as_posix(), source=str(source), issue=issue)
    db.execute("CREATE TABLE IF NOT EXISTS visual_baselines(run TEXT PRIMARY KEY, data TEXT NOT NULL)")

    def stored():
        row = db.execute("SELECT data FROM visual_baselines WHERE run=?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    saved = stored()
    if args.operation == "visual-baseline":
        raw = dict(level="visual", reason="Orca 사전 승인 표현 변경", screens=sorted(args.screen),
                   checks=sorted(args.check), rule_id=args.rule_id, files=sorted(args.file))
        change = ui_policy.classify(raw, settings)
        if change["level"] != "visual":
            raise ValueError("사전 승인된 표현 변경 규칙이 없습니다. 전체 UI 시안 비교와 사용자 승인이 필요합니다.")
        change["files"] = raw["files"]
        ui_source.inspect(root, project, source, db, change["screens"], change["files"])
        if not saved:
            receipt = dict(identity=identity, ui_change=change, visual_baseline=visual_evidence.baseline(source, change["files"]))
        with db:
            if not saved:
                db.execute("INSERT OR IGNORE INTO visual_baselines VALUES(?,?)",
                           (run_id, json.dumps(receipt, ensure_ascii=False)))
                saved = stored()
            if saved["identity"] != identity or saved["ui_change"] != change:
                raise ValueError("이 Orca 실행에 고정한 프로젝트·이슈·원본·규칙·범위와 다릅니다.")
            if args.issue_url:
                store_run_issue(db, run_id, args.issue_url, "assigned")
        emit(dict(run=run_id, directory=str(folder), **saved, instructions=visual_evidence.PROMPT))
        return 0

    if not saved or saved["identity"] != identity:
        raise ValueError("동일 프로젝트·이슈·작업 트리에서 먼저 고정한 visual-baseline이 필요합니다.")
    change = saved["ui_change"]
    if settings["preapproved_rules"].get(change["rule_id"]) != change["approved_rule"]:
        raise ValueError("구현 전 승인 규칙이 변경되었습니다. 전체 UI 시안 비교와 사용자 승인이 필요합니다.")
    run = dict(id=run_id, project=identity["project"], work_issue=args.issue_url,
               ui_change=change, visual_baseline=saved["visual_baseline"])
    ui_source.inspect(root, project, source, db, change["screens"], change["files"])
    report = visual_evidence.publish(root, run, source, args.directory or folder)
    visual_evidence.archive(root, db, run, report)
    emit(dict(run=run_id, **report))
    return 0
